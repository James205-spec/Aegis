// Desktop-Zugriff: Karte „Ægis möchte auf Ihren Mac zugreifen“ mit Erlauben/Ablehnen unter der Antwort im Chat,
// und der Bereich Einstellungen → Desktop-Zugriff (Freigabe nur auf dem Rechner selbst, Rechner, Protokoll).
// Ohne Knopfdruck passiert nichts; erlaubt kann auch in Telegram werden – die Karte zieht den Stand nach.
// i18n: all texts from the catalog
import { del, get, post, put } from './api.js';
import { askForMicrophone, watchTalkKey } from './sprechtaste.js';
import { actionSheet, clear, confirmDialog, h, icon, modal, promptDialog, relTime, toast, whenDropdownsClosed } from './ui.js';
import { locale, t } from './i18n.js';

const OPEN = new Set(['wartet', 'erlaubt', 'laeuft']);
const ACTING = new Set(['oeffnen', 'datei', 'browser', 'vordergrund', 'beenden', 'tippen', 'tasten', 'klicken', 'scrollen', 'ziehen', 'zeigen', 'einfuegen', 'auswaehlen']);
const ANNOUNCED = new Set();  // Ergebnis je Anfrage nur einmal nachladen lassen
const TONE = { wartet: 'warn', erlaubt: 'info', laeuft: 'info', erledigt: 'ok', fehler: 'bad', abgelehnt: 'off', abgelaufen: 'off' };

function systemIcon(system) {
  return system === 'windows' ? 'monitor' : system === 'mac' ? 'monitor' : 'server';
}

function minutesLeft(ts) {
  const left = Math.max(0, Math.round((ts * 1000 - Date.now()) / 60000));
  return left <= 1 ? t('access.noch1Minute') : t('access.nochMinuten', { left });
}

function viaText(via) {
  if ((via || '').startsWith('sitzung:')) return t('access.inDerLiveSitzung');
  return via === 'telegram' ? t('access.inTelegram') : via === 'ueberschreibung' ? t('access.durchDieSicherheitsUeberschreibung') : t('access.imChat');
}

const THUMBS = new Map();  // one picture per session: it stays while the band is drawn anew

/** Small live picture in the band (nightly list D18), a tap opens the page to watch. Not on the computer it shows. */
function thumb(s) {
  if (!s.sieht || s.hier) return null;
  if (THUMBS.has(s.id)) return THUMBS.get(s.id);
  const img = h('img', { alt: '' });
  const link = h('a', { class: 'zg-thumb', href: `#/live/${s.id}`, title: t('live.watch'), 'aria-label': t('live.watch'), hidden: true }, img);
  THUMBS.set(s.id, link);
  const next = () => { img.src = `/api/zugriff/sitzungen/${encodeURIComponent(s.id)}/bild?klein=true&t=${Date.now()}`; };
  let misses = 0;
  const later = () => setTimeout(() => {
    if (!link.isConnected) { THUMBS.delete(s.id); return; }
    if (document.hidden) later(); else next();
  }, 2500);
  img.addEventListener('load', () => { misses = 0; link.hidden = false; later(); });
  img.addEventListener('error', () => { misses += 1; if (misses > 2) link.hidden = true; later(); });
  next();
  return link;
}

/** Band „Live-Sitzung läuft“ – mit Restzeit und Beenden. Auch über dem Chat-Eingabefeld (liveBand). */
function sessionBand(s, onEnd, busy = false) {
  if (!s) return null;
  if (!s.aktiv) {
    const why = ['esc', 'maus', 'sprache'].includes(s.ended_via) ? t(`zugriff.ende.${s.ended_via}`) : s.ended_via === 'telegram' ? t('access.inTelegramBeendet') : s.ended_via === 'rechner' ? t('access.amRechnerBeendet')
      : s.ended_via === 'ersetzt' ? t('access.durchEineNeueErsetzt') : s.ended_at ? t('access.ended') : t('access.expired');
    return h('p', { class: 'zg-live off small' }, icon('stop', 13), t('access.liveSitzungOhneKarte', { why, anfragen: s.anfragen, v3: s.anfragen === 1 ? t('access.anfrage') : t('access.anfragen') }));
  }
  return h('div', { class: 'zg-live' },
    h('span', { class: 'zg-live-dot', 'aria-hidden': 'true' }), thumb(s),
    h('span', { class: 'grow' }, h('strong', {}, t('access.liveSitzungAuf', { geraet: s.geraet })),
      h('small', {}, t('access.ohneKarteDarf', { minutesLeft: minutesLeft(s.ends_at), anfragen: s.anfragen, v3: s.anfragen === 1 ? t('access.anfrage') : t('access.anfragen'), rechte_kurz: s.rechte_kurz.join(', ') }), s.schaut_zu ? ` · ${t('zugriff.schautZu')}` : '')),
    h('button', { class: 'btn small', type: 'button', disabled: busy, onClick: (e) => { e.stopPropagation(); onEnd(s); } }, icon('stop', 13), t('access.beenden')));
}

async function endSession(s) {
  try {
    await post(`/zugriff/sitzungen/${s.id}/beenden`, {});
    toast(t('access.liveSitzungBeendetAb'));
  } catch (error) { toast(error.message, 'error'); }
}

function statusText(z) {
  const where = viaText(z.decided_via);
  if (z.status === 'wartet') return t('access.wartetAufIhreErlaubnis', { minutesLeft: minutesLeft(z.expires_at) });
  if (z.status === 'erlaubt') return z.geraet.online ? t('access.erlaubtLegtGleichLos', { where, name: z.geraet.name }) : t('access.erlaubtLaeuftSobaldErreichbar', { where, name: z.geraet.name });
  if (z.status === 'laeuft') return t('access.laeuftAuf', { name: z.geraet.name });
  if (z.status === 'erledigt') return t('access.erledigtErlaubt', { where, v2: z.entschieden_von ? t('access.von', { entschieden_von: z.entschieden_von }) : '' });
  if (z.status === 'fehler') return t('access.fehlgeschlagen', { fehler: z.fehler });
  if (z.status === 'abgelehnt') return t('access.abgelehntEsIstNichts', { where });
  return t('access.abgelaufenEsIstNichts');
}

/** Karte unter einer Antwort. Fragt den Stand nach, solange die Anfrage offen ist. */
export function zugriffCard(ref) {
  const card = h('section', { class: 'zg-card glass', dataset: { zugriff: ref.id } }, h('div', { class: 'zg-loading muted small' }, t('access.zugriffsanfrageWirdGeladen')));
  let z = null;
  let busy = false;
  let timer = null;

  const schedule = () => {
    clearTimeout(timer);
    if (!z || (!OPEN.has(z.status) && !z.sitzung?.aktiv)) return;
    timer = setTimeout(() => whenDropdownsClosed(load), z.status === 'wartet' ? 4000 : OPEN.has(z.status) ? 1000 : 15000);
  };

  async function load() {
    if (!card.isConnected && z) return;  // Chat verlassen: nicht weiter nachfragen
    const before = z?.status;
    const liveBefore = Boolean(z?.sitzung?.aktiv);
    try { z = await get(`/zugriff/${ref.id}`); } catch (error) { if (!z) clear(card, h('p', { class: 'muted small' }, error.message)); return; }
    draw();
    // Sitzung woanders gestartet oder beendet (Telegram, Rechner): das Band über dem Eingabefeld nachziehen
    if (Boolean(z.sitzung?.aktiv) !== liveBefore && (liveBefore || z.sitzung?.zugriff_id === z.id)) {
      window.dispatchEvent(new CustomEvent('aegis:zugriff-sitzung', { detail: { conversation_id: z.conversation_id } }));
    }
    // Ergebnis da: Die Nachricht mit Bildschirmfoto & Co. steht jetzt im Gespräch – Verlauf nachladen
    // Ohne Karte erlaubt (Sicherheits-Überschreibung) ist er oft schon fertig, bevor die Karte das erste Mal nachsieht
    const finishedUnseen = !before && !OPEN.has(z.status) && z.finished_at && Date.now() / 1000 - z.finished_at < 30;
    if (((before && OPEN.has(before)) || finishedUnseen) && !OPEN.has(z.status) && !ANNOUNCED.has(z.id)) {
      ANNOUNCED.add(z.id);
      window.dispatchEvent(new CustomEvent('aegis:zugriff', { detail: { conversation_id: z.conversation_id } }));
    }
    schedule();
  }

  async function decide(erlauben, sitzung = false) {
    busy = true; draw();
    try {
      z = await post(`/zugriff/${ref.id}/entscheiden`, { erlauben, sitzung });
      toast(!erlauben ? t('access.abgelehntEsPassiertNichts') : sitzung
        ? t('access.liveSitzungGestartetMinuten', { sitzung_minuten: z.sitzung_minuten })
        : t('access.erlaubtGisGreiftAuf', { name: z.geraet.name }));
      window.dispatchEvent(new CustomEvent('aegis:zugriff-sitzung', { detail: { conversation_id: z.conversation_id } }));
    } catch (error) { toast(error.message, 'error'); await load(); }
    busy = false; draw(); schedule();
  }

  async function stopSession(s) {
    busy = true; draw();
    await endSession(s);
    window.dispatchEvent(new CustomEvent('aegis:zugriff-sitzung', { detail: { conversation_id: z.conversation_id } }));
    busy = false; await load();
  }

  function draw() {
    if (!z) return;
    const g = z.geraet;
    const who = !z.wer || z.wer === 'Ægis' ? 'Ægis' : z.wer;
    card.className = `zg-card glass tone-${TONE[z.status] || 'off'}`;
    clear(card,
      h('header', {},
        h('span', { class: 'zg-icon' }, icon(systemIcon(g.system), 18)),
        h('div', { class: 'grow' },
          h('strong', {}, z.status === 'wartet' ? t('access.moechteAufIhrenZugreifen', { who, system_label: g.system_label }) : t('access.zugriffAuf', { system_label: g.system_label, name: g.name })),
          h('small', {}, t('access.deviceState', { name: g.name, state: g.online ? t('access.reachable') : t('access.geradeNichtErreichbar') }))),
        h('span', { class: `zg-pill ${TONE[z.status] || 'off'}` }, z.status_text)),
      z.anlass ? h('p', { class: 'zg-anlass' }, z.anlass) : null,
      h('ol', { class: 'zg-steps' }, z.schritte.map((s, i) => {
        const done = z.ergebnis[i];
        return h('li', { class: done ? (done.ok ? 'ok' : 'bad') : '' },
          done ? icon(done.ok ? 'check' : 'x', 13) : null, h('span', {}, s.text),
          done?.ms ? h('span', { class: 'zg-ms' }, duration(done.ms)) : null);
      })),
      z.rechte.length ? h('p', { class: 'zg-rechte muted small' }, icon('shield', 12), t('access.braucht', { join: z.rechte.join(' · ') })) : null,
      z.status === 'wartet' && z.darf_entscheiden ? h('div', { class: 'zg-actions' },
        h('button', { class: 'btn', type: 'button', disabled: busy, onClick: (e) => { e.stopPropagation(); decide(false); } }, icon('x', 14), t('access.ablehnen')),
        h('button', { class: 'btn primary', type: 'button', disabled: busy, onClick: (e) => { e.stopPropagation(); decide(true); } }, icon('check', 14), t('access.erlauben')),
        z.sitzung_moeglich ? h('button', { class: 'btn zg-live-btn', type: 'button', disabled: busy, onClick: (e) => { e.stopPropagation(); decide(true, true); } }, icon('bolt', 14), t('access.liveSitzungMin', { sitzung_minuten: z.sitzung_minuten })) : null,
        h('span', { class: 'muted small grow' }, t('access.ohneIhrErlaubenPassiert'))) :
        h('p', { class: 'zg-status small' }, icon(z.status === 'erledigt' ? 'check' : z.status === 'fehler' ? 'alert' : OPEN.has(z.status) ? 'clock' : 'x', 13), statusText(z)),
      z.status === 'wartet' && z.darf_entscheiden && z.sitzung_moeglich ? h('p', { class: 'zg-live-hint muted small' }, icon('bolt', 12),
        t('access.liveSitzungMinutenLang', { sitzung_minuten: z.sitzung_minuten, join: z.sitzung_rechte.join(', ') }), z.sitzung_sieht ? ` ${t('zugriff.zusehenHinweis')}` : '') : null,
      z.finished_at && z.ergebnis.some((s) => s.ok && ACTING.has(s.aktion)) && z.schritte[0]?.aktion !== 'ablauf' ? h('div', { class: 'zg-actions' },
        h('button', { class: 'btn small ghost', type: 'button', onClick: (e) => { e.stopPropagation(); saveWorkflow(z.id); } }, icon('refresh', 13), t('zugriff.ablauf.speichern'))) : null,
      z.sitzung && z.sitzung.zugriff_id === z.id ? sessionBand(z.sitzung, stopSession, busy) : null,
      z.dateien.length ? h('div', { class: 'zg-shots' }, z.dateien.filter((f) => f.mime.startsWith('image/')).map((f) =>
        h('a', { href: f.url, target: '_blank', rel: 'noopener', onClick: (e) => e.stopPropagation() }, h('img', { src: f.url, alt: f.name, loading: 'lazy' })))) : null);
  }

  load();
  return card;
}

/** Save what has just run as a workflow (nightly list D16): name it, leave out what is not needed. */
async function saveWorkflow(zugriffId) {
  let found;
  try { found = await get(`/zugriff/${zugriffId}/ablauf`); } catch (error) { toast(error.message, 'error'); return; }
  const name = h('input', { type: 'text', maxlength: 80, placeholder: t('zugriff.ablauf.beispiel') });
  const boxes = found.schritte.map((s) => h('input', { type: 'checkbox', checked: s.empfohlen, disabled: Boolean(s.grund) }));
  const save = async (ersetzen = false) => {
    const auswahl = boxes.flatMap((box, i) => (box.checked ? [i] : []));
    try {
      const saved = await post('/zugriff/ablaeufe', { name: name.value, zugriff_id: zugriffId, auswahl, ersetzen });
      toast(t('zugriff.ablauf.gespeichert', { name: saved.name }));
    } catch (error) {
      const same = !ersetzen && (await get('/zugriff/ablaeufe')).ablaeufe.find((a) => a.name.toLowerCase() === name.value.trim().toLowerCase());
      if (!same) throw error;
      if (!await confirmDialog(t('zugriff.ablauf.speichern'), t('zugriff.ablauf.ersetzenFrage', { name: same.name }), t('zugriff.ablauf.ersetzen'))) return false;
      return save(true);
    }
    return true;
  };
  modal({
    title: t('zugriff.ablauf.speichern'),
    body: h('div', { class: 'form' },
      h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('zugriff.ablauf.name')), name),
      h('p', { class: 'field-help' }, t('zugriff.ablauf.schritte')),
      h('div', { class: 'zg-record' }, found.schritte.map((s, i) => h('label', { class: s.grund ? 'off' : '' }, boxes[i],
        h('span', {}, s.text, s.grund ? h('small', {}, t('zugriff.ablauf.gehtNicht', { grund: s.grund })) : null))))),
    actions: [{ label: t('common.cancel') }, { label: t('common.save'), kind: 'primary', run: () => save() }],
  });
}

/** 85 ms, 1,3 s – how long a step took on the computer (nightly list D12). */
export function duration(ms) {
  if (ms < 1) return '< 1 ms';
  return ms < 1000 ? `${Math.round(ms).toLocaleString(locale())} ms` : `${(ms / 1000).toLocaleString(locale(), { minimumFractionDigits: 1, maximumFractionDigits: 1 })} s`;
}

/** Band über dem Eingabefeld, solange in diesem Chat eine Live-Sitzung läuft – immer sichtbar, mit „Beenden“. */
export function liveBand(conversationId) {
  const box = h('div', { class: 'zg-live-band', hidden: true });
  let timer = null;
  const onEvent = (event) => { if (event.detail?.alle || event.detail?.conversation_id === conversationId()) load(); };
  async function load() {
    clearTimeout(timer);
    if (!box.isConnected && box.dataset.drawn) { window.removeEventListener('aegis:zugriff-sitzung', onEvent); return; }
    box.dataset.drawn = '1';
    const id = conversationId();
    if (!id) { box.hidden = true; return; }
    try {
      const { sitzungen } = await get(`/zugriff/sitzungen?conversation_id=${encodeURIComponent(id)}`);
      const s = sitzungen[0];
      box.hidden = !s;
      if (!s) { clear(box); return; }  // ohne Sitzung nicht nachfragen – Karten melden eine neue Sitzung selbst
      clear(box, sessionBand(s, async (one) => { await endSession(one); onEvent({ detail: { conversation_id: id } }); }));
      timer = setTimeout(() => whenDropdownsClosed(load), 10000);
    } catch { /* still: beim nächsten Ereignis wieder */ }
  }
  window.addEventListener('aegis:zugriff-sitzung', onEvent);
  setTimeout(load, 0);
  return box;
}

// --- Einstellungen → Desktop-Zugriff -----------------------------------------------------------------------------
function switchRow(label, help, checked, onChange, disabled = false) {
  return h('div', { class: 'field switch-field' },
    h('div', {}, h('span', { class: 'field-label' }, label), help ? h('span', { class: 'field-help' }, help) : null),
    h('label', { class: 'switch' }, h('input', { type: 'checkbox', checked, disabled, onChange: (e) => onChange(e.target.checked) }), h('i')));
}

export async function renderZugriffTab(content, { control } = {}) {
  let data = await get('/zugriff');
  const box = h('div', { class: 'zg-tab' });
  content.append(box);

  async function save(aktiv, rechte, message = '', { mausStopp, zusehen, sprechtaste, klickmodell } = {}) {
    try {
      data.dieser_rechner = await put('/zugriff/dieser-rechner', { aktiv, rechte, maus_stopp: mausStopp, zusehen, sprechtaste, klickmodell });
      data = await get('/zugriff');
      toast(message || aktiv ? (message || t('access.gespeichertGisDarfJetzt')) : t('access.ausgeschaltetGisKannDiesen'));
    } catch (error) { toast(error.message, 'error'); }
    draw();
  }

  function thisDevice() {
    const d = data.dieser_rechner;
    if (!d.verfuegbar) {
      return h('section', { class: 'panel glass' }, h('h3', {}, t('access.dieserRechner')),
        h('p', { class: 'muted' }, d.lokal ? t('access.desktopZugriffGibtEs')
          : t('access.gisLaeuftHierAls')));
    }
    const foreign = Boolean(d.besitzer) && !d.ist_besitzer;
    return h('section', { class: 'panel glass' },
      h('h3', {}, t('access.dieser', { system_label: d.system_label, name: d.name })),
      h('p', { class: 'muted' }, t('access.gisDarfDiesenRechner')),
      foreign ? h('p', { class: 'form-error' }, t('access.freigegebenVonNurDiese', { besitzer: d.besitzer })) : null,
      h('div', { class: 'form' },
        switchRow(t('access.desktopZugriffErlauben'), d.aktiv ? t('access.anAnfragenGehenAn', { v1: d.besitzer || t('access.sie') }) : t('access.ausGisKannDiesen'), d.aktiv, (on) => save(on, d.rechte.length ? d.rechte : ['sehen']), foreign),
        h('div', { class: 'zg-rights' }, Object.entries(d.alle_rechte).map(([key, label]) => h('label', { class: `zg-right ${d.rechte.includes(key) ? 'on' : ''}` },
          h('input', { type: 'checkbox', checked: d.rechte.includes(key), disabled: foreign, onChange: (e) => {
            const next = e.target.checked ? [...new Set([...d.rechte, key])] : d.rechte.filter((r) => r !== key);
            save(d.aktiv && next.length > 0, next, d.aktiv && next.length ? t('access.rechteGespeichert') : '');
          } }),
          h('span', {}, h('strong', {}, { sehen: t('access.bildschirmSehen'), programme: t('access.programmeOeffnen'), bedienen: t('access.tippenUndKlicken') }[key]), h('small', {}, label))))),
        switchRow(t('zugriff.mausStopp'), t('zugriff.mausStoppHilfe'), d.maus_stopp, (on) => save(d.aktiv, d.rechte, t('zugriff.gespeichert'), { mausStopp: on }), foreign),
        switchRow(t('zugriff.zusehen'), t('zugriff.zusehenHilfe'), d.zusehen, (on) => save(d.aktiv, d.rechte, t('zugriff.gespeichert'), { zusehen: on }), foreign || !d.rechte.includes('sehen')),
        switchRow(t('zugriff.sprechen'), t(d.system === 'mac' ? 'zugriff.sprechen.hilfeMac' : 'zugriff.sprechen.hilfePc'), d.sprechtaste, async (on) => { await save(d.aktiv, d.rechte, t('zugriff.gespeichert'), { sprechtaste: on }); if (on) { await askForMicrophone(); watchTalkKey(); } }, foreign || !d.besitzer),
        switchRow(t('zugriff.klick'), `${t('zugriff.klick.hilfe')} ${t(`zugriff.klick.${d.klickmodell_stand.art}`, d.klickmodell_stand)}`, d.klickmodell, (on) => save(d.aktiv, d.rechte, t('zugriff.gespeichert'), { klickmodell: on }), foreign || !d.rechte.includes('sehen')),
        d.bildschirme?.length > 1 ? h('p', { class: 'field-help' }, icon('monitor', 12), ' ', t('zugriff.schirme', { liste: d.bildschirme.map((s) => t('zugriff.schirm', { ...s, skala: s.faktor > 1 ? t('zugriff.schirm.skala', { prozent: Math.round(s.faktor * 100) }) : '' })).join(' · ') })) : null,
        d.hinweis ? h('p', { class: 'field-help' }, icon('info', 12), ' ', d.hinweis) : null));
  }

  function devices() {
    const list = data.geraete;
    return h('section', { class: 'panel glass' }, h('h3', {}, t('access.ihreRechner')),
      list.length ? h('div', { class: 'zg-devices' }, list.map((g) => h('div', { class: 'zg-device' },
        h('span', { class: 'zg-icon' }, icon(systemIcon(g.system), 18)),
        h('div', { class: 'grow' }, h('strong', {}, `${g.name}${g.hier ? t('access.dieserRechner2') : ''}`),
          h('small', {}, `${g.system_label} · ${g.online ? t('access.reachable') : t('access.lastSeen', { when: relTime(g.last_seen) })}`)),
        h('span', { class: `zg-pill ${g.aktiv ? 'ok' : 'off'}` }, g.aktiv ? t('access.freigegebenVon3Rechten', { rechteCount: g.rechte.length }) : t('access.aus')))))
        : h('p', { class: 'muted' }, t('access.nochKeinRechnerFreigegeben')),
      h('div', { class: 'form' }, control ? control('zugriff_telegram') : null,
        data.telegram && !data.telegram_verknuepft ? h('p', { class: 'field-help' }, t('access.ihrTelegramIstNoch')) : null));
  }

  function log() {
    const rows = data.verlauf;
    return h('section', { class: 'panel glass' }, h('h3', {}, t('access.protokoll')),
      h('p', { class: 'muted' }, t('access.jedeAnfrageErlaubtAbgelehnt')),
      rows.length ? h('table', { class: 'table zg-log' },
        h('thead', {}, h('tr', {}, h('th', {}, t('access.wann')), h('th', {}, t('access.rechner')), h('th', {}, t('access.schritte')), h('th', {}, t('access.stand')))),
        h('tbody', {}, rows.map((z) => h('tr', {},
          h('td', {}, relTime(z.created_at)),
          h('td', {}, z.geraet.name, z.wer && z.wer !== 'Ægis' ? h('small', { class: 'muted' }, ` · ${z.wer}`) : null),
          h('td', {}, z.schritte.map((s) => s.text).join(' · ')),
          h('td', {}, h('span', { class: `zg-pill ${TONE[z.status] || 'off'}` }, z.status_text),
            z.decided_via ? h('small', { class: 'muted' }, ` ${z.decided_via === 'telegram' ? t('access.telegram') : z.decided_via.startsWith('sitzung:') ? t('access.liveSitzung') : z.decided_via === 'ueberschreibung' ? t('access.ueberschreibung') : t('access.chat')}`) : null)))))
        : h('p', { class: 'muted' }, t('access.nochKeineZugriffe')));
  }

  function sessions() {
    const rows = data.sitzungen || [];
    const live = rows.filter((s) => s.aktiv);
    return h('section', { class: 'panel glass' }, h('h3', {}, t('access.liveSitzungen')),
      h('p', { class: 'muted' }, t('access.aufEinerZugriffskarteKoennen')),
      live.length ? h('div', { class: 'zg-sessions' }, live.map((s) => sessionBand(s, async (one) => { await endSession(one); data = await get('/zugriff'); draw(); }))) : null,
      live.length > 1 ? h('button', { class: 'btn', type: 'button', onClick: async () => {
        try { const r = await post('/zugriff/sitzungen/beenden', {}); toast(t('access.liveSitzungenBeendet', { beendet: r.beendet })); } catch (error) { toast(error.message, 'error'); }
        data = await get('/zugriff'); draw();
      } }, icon('stop', 14), t('access.alleBeenden')) : null,
      !live.length ? h('p', { class: 'muted small' }, rows.length ? t('access.geradeLaeuftKeineZuletzt', { started_at: relTime(rows[0].started_at), geraet: rows[0].geraet, anfragen: rows[0].anfragen, v4: rows[0].anfragen === 1 ? t('access.anfrage') : t('access.anfragen') }) : t('access.nochKeineLiveSitzung')) : null);
  }

  /** Recorded workflows (nightly list D16): repeat, rename, delete. */
  function workflows() {
    const rows = data.ablaeufe || [];
    const again = async () => { data = await get('/zugriff'); draw(); };
    const repeat = async (a) => {
      try {
        const asked = await post(`/zugriff/ablaeufe/${a.id}/starten`, {});
        modal({ title: a.name, body: zugriffCard({ id: asked.id }), onClose: again, actions: [{ label: t('common.close') }] });
      } catch (error) { toast(error.message, 'error'); }
    };
    const more = (a) => actionSheet({ title: a.name, actions: [
      { label: t('zugriff.ablauf.umbenennen'), icon: 'edit', run: async () => {
        const name = await promptDialog(t('zugriff.ablauf.umbenennen'), t('zugriff.ablauf.name'), a.name);
        if (name) { await put(`/zugriff/ablaeufe/${a.id}`, { name }); await again(); }
      } },
      { label: t('zugriff.ablauf.loeschen'), icon: 'trash', danger: true, run: async () => {
        if (!await confirmDialog(t('zugriff.ablauf.loeschenFrage', { name: a.name }), t('zugriff.ablauf.loeschenText'))) return;
        await del(`/zugriff/ablaeufe/${a.id}`); toast(t('zugriff.ablauf.geloescht')); await again();
      } }] });
    return h('section', { class: 'panel glass zg-flows' }, h('h3', {}, t('zugriff.ablauf')),
      h('p', { class: 'muted' }, t('zugriff.ablauf.hilfe')),
      rows.length ? h('div', { class: 'zg-devices' }, rows.map((a) => h('div', { class: 'zg-device' },
        h('span', { class: 'zg-icon' }, icon('refresh', 18)),
        h('details', { class: 'grow' }, h('summary', {}, h('strong', {}, a.name),
          h('small', {}, t('zugriff.ablauf.zeile', { geraet: a.geraet, anzahl: a.schritte.length, stand: a.zuletzt ? t('zugriff.ablauf.zuletzt', { wann: relTime(a.zuletzt) }) : t('zugriff.ablauf.nie') }))),
          h('ol', { class: 'zg-steps' }, a.schritte.map((s) => h('li', {}, h('span', {}, s))))),
        h('button', { class: 'btn small', type: 'button', onClick: () => repeat(a) }, icon('play', 13), t('zugriff.ablauf.wiederholen')),
        h('button', { class: 'icon-btn', type: 'button', title: t('zugriff.ablauf.mehr', { name: a.name }), 'aria-label': t('zugriff.ablauf.mehr', { name: a.name }), onClick: () => more(a) }, icon('more', 16)))))
        : h('p', { class: 'muted small' }, t('zugriff.ablauf.leer')));
  }

  let measured = null;
  let measuring = false;
  async function measure() {
    measuring = true; draw();
    try { measured = (await post('/zugriff/messen', {})).messung; } catch (error) { toast(error.message, 'error'); }
    measuring = false; draw();
  }

  /** How fast? Typical duration per step from the log, and a measurement of this computer at the press of a button. */
  function speed() {
    const rows = data.tempo || [];
    const d = data.dieser_rechner;
    const can = d.verfuegbar && d.aktiv && d.ist_besitzer && d.rechte.includes('sehen');
    const table = (head, body) => h('table', { class: 'table zg-tempo' }, h('thead', {}, h('tr', {}, head.map((x) => h('th', {}, x)))), h('tbody', {}, body));
    return h('section', { class: 'panel glass' }, h('h3', {}, t('zugriff.tempo')),
      h('p', { class: 'muted' }, t('zugriff.tempo.hilfe')),
      rows.length ? table([t('zugriff.tempo.schritt'), t('zugriff.tempo.typisch'), t('zugriff.tempo.neunzig'), t('zugriff.tempo.anzahl')], rows.slice(0, 10).map((r) => h('tr', {},
        h('td', {}, r.text, r.web ? h('small', { class: 'muted' }, ` · ${t('zugriff.tempo.webseite')}`) : null),
        h('td', {}, duration(r.ms)), h('td', {}, duration(r.ms_90)), h('td', {}, r.anzahl.toLocaleString(locale()))))) : h('p', { class: 'muted small' }, t('zugriff.tempo.leer')),
      can ? h('div', { class: 'zg-messen' },
        h('button', { class: 'btn', type: 'button', disabled: measuring, onClick: measure }, icon('clock', 14), measuring ? t('zugriff.tempo.misst') : t('zugriff.tempo.messen')),
        h('span', { class: 'muted small' }, t('zugriff.tempo.messenHilfe'))) : null,
      measured ? table([t('zugriff.tempo.diesesGeraet', { name: d.name }), t('zugriff.tempo.typisch')], measured.map((m) => h('tr', {},
        h('td', {}, t(`zugriff.tempo.was.${m.was}`)), h('td', {}, m.ms === null ? h('span', { class: 'muted small' }, m.fehler) : duration(m.ms))))) : null);
  }

  function draw() { clear(box, thisDevice(), sessions(), workflows(), devices(), speed(), log()); }
  draw();
}
