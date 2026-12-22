// Feintuning lokaler Modelle: Hardware-Eignung, Datensätze, Training live, Vorher/Nachher, Bereitstellen.
// i18n: all texts from the catalog
import { api, del, get, patch, post, put } from '../api.js';
import { actionSheet, clear, confirmDialog, h, icon, modal as sheet, num, relTime, toast, whenDropdownsClosed } from '../ui.js';
import { navigate } from '../app.js';
import { lazy, locale, t, tn } from '../i18n.js';
import { arenaView, evaluationSection } from './arena.js';
import { teacherDialog, teacherPanel, teacherProgress } from './lehrer.js';
import { versionField, versionsView } from './versionen.js';
import { judgeActive, judgeNote, judgePanel } from './pruefer.js';
import { mergeLink, mergePanel, mergePartners, mergeView } from './merge.js';
import { coolingLine, nightButton, nightLink, nightView } from './night.js';
import { searchPanel } from './search.js';
import { READING_KEYS, readingField, readingPanel } from './reading.js';
import { benchPanel, testDetail, testsView } from './modelltests.js';

if (!document.getElementById('finetune-css')) {
  document.head.append(h('link', { id: 'finetune-css', rel: 'stylesheet', href: '/static/css/finetune.css' }));
}

// The server writes this line in German in front of an attached file's text (aegis/chat attachments)
const ATTACHED = '--- Angeh\u00e4ngte Datei:';
const ATTACHED_HEAD = /^--- Angeh\u00e4ngte Datei: [^\n]*---\n?/;
const FIT = lazy(() => ({ gut: [t('ft.fitsWell'), 'ok'], knapp: [t('ft.fitsTight'), 'warn'], zu_gross: [t('ft.zuGross'), 'bad'] }));
const KIND_ICONS = { richtlinien: 'shield', charakter: 'spark', wissen: 'book', schreibstil: 'chat', frei: 'edit' };
const STATUS_CLASS = { wartet: 'wait', laeuft: 'run', fertig: 'ok', fehler: 'bad', abgebrochen: 'muted', unterbrochen: 'warn' };
const PHASES_ADAPTER = ['vorbereiten', 'download', 'laden', 'training', 'vergleich', 'export', 'bereitstellen', 'probelauf'];
const PHASES_FUSED = ['vorbereiten', 'download', 'laden', 'training', 'vergleich', 'verschmelzen', 'komprimieren', 'bereitstellen', 'probelauf'];
const PHASES_DPO = ['vorbereiten', 'laden', 'selbstpruefung', 'referenz', 'training', 'vergleich', 'export', 'bereitstellen', 'probelauf'];
const PHASES_MERGE = ['zusammenfuehren', 'vergleich', 'verschmelzen', 'komprimieren', 'bereitstellen', 'probelauf'];
const PHASE_SHORT = lazy(() => ({ get lesen() { return t('read.phase'); }, get zusammenfuehren() { return t('merge.phase'); }, get komprimieren() { return t('fttech.phaseCompress'); }, beenden: t('ft.beenden'), selbstpruefung: t('ft.selbstpruefung'), referenz: t('ft.referenz'), vorbereiten: t('ft.daten'), download: 'Download', laden: t('ft.laden'), training: t('ft.training'), vergleich: t('ft.bewertung'), export: t('ft.adapter'), verschmelzen: t('ft.verschmelzen'), bereitstellen: t('ft.bereitstellen'), basismodell: t('ft.basismodell'), probelauf: t('ft.probelauf') }));
const PHASE_GROUP = { daten: 'laden', werkzeuge: 'komprimieren', umwandeln: 'komprimieren', wichtigkeit: 'komprimieren' };
const TIP_ICONS = { problem: 'alert', hinweis: 'info', chance: 'spark', gut: 'check' };
const PROBE_TEXT = lazy(() => ({ ok: t('ft.probeOk'), leer: t('ft.antwortetNicht'), wirr: t('ft.probeGarbled'), fehler: t('ft.fehler'), nicht_geprueft: t('ft.nichtGeprueft') }));
const TOOL_PROBE_TEXT = lazy(() => ({ ok: t('ft.werkzeugeErkannt'), kein_aufruf: t('ft.ruftKeinWerkzeugAuf'), falsch: t('ft.falschesWerkzeug'), nicht_unterstuetzt: t('ft.ollamaKeineWerkzeuge'), fehler: t('ft.werkzeugeFehler') }));
const VERDICT_CLASS = { richtig: 'ok', teilweise: 'warn', falsch: 'bad' };
const ART_LABELS = lazy(() => ({ schild: t('ft.schild'), visitenkarte: t('ft.visitenkarte'), rechnung: t('ft.rechnung'), webseite: t('ft.webseite'), plakat: t('ft.plakat'), foto: t('ft.foto'), person: t('ft.personenfoto'), mac: t('ft.macBildschirm'), windows: t('ft.windowsBildschirm') }));
const ORIGINS = lazy(() => ({ generiert: t('ft.kiLehrer'), regel: t('ft.regel'), manuell: t('ft.originOwn'), import: t('ft.import'), umformuliert: t('ft.umformuliert'), abgrenzung: t('ft.abgrenzung'), chat: t('ft.gisChat'), schreibstil: t('ft.whatsapp'), web: t('ft.web'), vorlage: t('ft.vorlage'), huggingface: t('ft.huggingFace'), feedback: t('ft.chatFeedback'), arena: t('ft.modellArena'), lehrer: t('ft.lehrerModell') }));
const FILTERS = lazy(() => [['', t('ft.alle')], ['test', t('ft.testfragen')], ['aus', t('ft.gesperrt')], ['generiert', t('ft.kiLehrer')], ['regel', t('ft.regel')], ['import', t('ft.import')], ['umformuliert', t('ft.umformuliert')], ['abgrenzung', t('ft.abgrenzung')], ['chat', t('ft.gisChats')], ['schreibstil', t('ft.whatsapp')], ['web', t('ft.web')], ['vorlage', t('ft.vorlage')], ['huggingface', t('ft.huggingFace')], ['feedback', t('ft.chatFeedback')], ['arena', t('ft.modellArena')], ['lehrer', t('ft.lehrerModell')], ['manuell', t('ft.eigene')]]);
const ADV_LABELS = lazy(() => ({
  iters: [t('ft.trainingsschritte'), t('ft.festeZahlAnSchritten')],
  epochs: [t('ft.durchlaeufeEpochen'), t('ft.wieOftJedesBeispiel')], rank: [t('ft.loraRang'), t('ft.groesseDesAdaptersHoeher')],
  learning_rate: [t('ft.lernrate'), t('ft.wieStarkJederSchritt')], batch_size: [t('ft.batchGroesse'), t('ft.beispieleJeSchritt')],
  grad_accumulation_steps: [t('ft.gradientenSammeln'), t('ft.mehrereSchritteZusammenfassenSpart')], max_seq_length: [t('ft.maxLaengeTokens'), t('ft.ohneAngabeRichtetSie')],
  dropout: [t('ft.dropout'), t('ft.gegenAuswendiglernenBeiWenigen')], scale: [t('ft.loraSkalierung'), t('ft.wieStarkDerAdapter')],
  warmup: [t('ft.aufwaermschritte'), t('ft.lernrateLangsamHochfahren')], patience: [t('ft.fruehesStoppenNach'), t('ft.pruefungenOhneVerbesserung0')],
  weight_decay: [t('ft.weightDecay'), t('ft.nurBeiAdamW')], seed: [t('ft.zufallswert'), t('ft.gleicherWertReproduzierbaresTraining')], eval_every: [t('ft.pruefenAlleSchritte'), ''],
  num_layers: [t('ft.schichten'), t('ft.1AlleSchichten')],
  neftune: [t('ft.neftune'), t('ft.etwasRauschenAufDie')],
  loraplus: [t('ft.lora'), t('ft.dieBMatrizenLernen')],
  get beta() { return [t('fttech.beta'), t('fttech.betaHelp')]; },
  get gamma() { return [t('fttech.gamma'), t('fttech.gammaHelp')]; },
  get samples() { return [t('fttech.samples'), t('fttech.samplesHelp')]; },
}));
const QUANT_LABELS = () => ({ auto: t('fttech.quantAuto'), q4_K_M: t('fttech.quantQ4'), q5_K_M: t('fttech.quantQ5'), q8_0: t('fttech.quantQ8') });
const CHOICE_LABELS = lazy(() => ({
  schedule: [t('ft.lernratenVerlauf'), { konstant: t('ft.konstant'), cosinus: t('ft.cosinusMitAufwaermen') }],
  targets: [t('ft.trainierteTeile'), { alle: t('ft.alle7ModuleEmpfohlen'), attention: t('ft.nurAttentionQK'), standard: t('ft.nurQVBis') }],
  optimizer: [t('ft.optimierer'), { adam: t('ft.adam'), adamw: t('ft.adamw') }],
  get quant() { return [t('fttech.quant'), QUANT_LABELS()]; },
  get objective() { return [t('fttech.goal'), { sft: t('fttech.goalSft'), dpo: t('fttech.goalDpo'), orpo: t('fttech.goalOrpo'), simpo: t('fttech.goalSimpo'), kto: t('fttech.goalKto'), grpo: t('fttech.goalGrpo') }]; },
}));
const PREFERENCE = { dpo: 'DPO', orpo: 'ORPO', simpo: 'SimPO', kto: 'KTO', grpo: 'GRPO' };  // with a reference pass: DPO and KTO
const KIND_TEXT = lazy(() => ({ falsche_zahl: t('ft.falscheZahlen'), unvollstaendig: t('ft.unvollstaendig'), erfundener_zusatz: t('ft.erfundenerZusatz'), ausweichend: t('ft.kindEvasive'), erfunden: t('ft.kindInvented'), eigener_fehler: t('ft.eigeneFehler'), get gut() { return t('fttech.kindGood'); }, get daumen_runter() { return t('fttech.kindDown'); }, get feedback() { return t('fttech.kindFeedback'); }, get arena() { return t('fttech.kindArena'); } }));
const AP_STATE_ICON = { fertig: 'check', aktiv: 'pulse', fehler: 'alert', offen: '' };
const LOG_ICON = { start: 'play', entscheidung: 'spark', ergebnis: 'chart', verworfen: 'x', skip: 'chevron', warnung: 'alert', fehler: 'alert', fertig: 'check', stopp: 'stop', daten: 'table', info: 'info' };
const scoreClass = (v) => (v == null ? '' : v >= 70 ? 'ok' : v >= 40 ? 'warn' : 'bad');

const minutes = (s) => {
  if (!s) return '–';
  if (s < 90) return t('ft.ca1Min');
  if (s < 3600) return t('ft.caMin', { v1: Math.round(s / 60) });
  return t('ft.caStd', { replace: (s / 3600).toLocaleString(locale(), { minimumFractionDigits: 1, maximumFractionDigits: 1 }) });
};
const fileSize = (bytes) => (bytes >= 1e8 ? gb(bytes / 1e9) : `${num(Math.max(1, Math.round((bytes || 0) / 1e6)))} MB`);
const gb = (v) => `${(v || 0).toLocaleString(locale(), { maximumFractionDigits: 1 })} GB`;
// Download des Basismodells: Größe, Tempo, Restzeit (seit 0.53.0 meldet der Worker Bytes statt nur „Datei x von y“)
const bytes = (n) => (n >= 1e9 ? `${(n / 1e9).toLocaleString(locale(), { minimumFractionDigits: 1, maximumFractionDigits: 1 })} GB`
  : n >= 1e6 ? `${Math.round(n / 1e6).toLocaleString(locale())} MB` : `${Math.round((n || 0) / 1e3).toLocaleString(locale())} KB`);
const rate = (n) => t('ft.mbS', { v1: ((n || 0) / 1e6).toLocaleString(locale(), { minimumFractionDigits: 1, maximumFractionDigits: 1 }) });
const dlPercent = (d) => (d?.total_bytes ? Math.min(100, (100 * (d.bytes || 0)) / d.total_bytes) : d?.total ? (100 * (d.done || 0)) / d.total : 0);
const isDownloading = (job) => job.status === 'laeuft' && job.phase === 'download' && job.progress?.download;
const repoShort = (repo) => (repo || '').split('/').pop();
const stars = (n) => h('span', { class: 'ft-stars', title: ['', t('ft.deutschEinfach'), t('ft.deutschOrdentlich'), t('ft.deutschGut')][n] }, '●'.repeat(n), h('i', {}, '●'.repeat(3 - n)));

export async function renderFinetune(main, parts, query) {
  const page = h('div', { class: 'page ft' });
  clear(main, page);
  let timer = 0;
  const cleanup = () => clearInterval(timer);
  const poll = (fn, ms = 2000) => { timer = setInterval(() => { if (page.isConnected && document.visibilityState === 'visible') whenDropdownsClosed(fn); }, ms); };
  if (parts[0] === 'neu') await newDataset(page, query);
  else if (parts[0] === 'daten' && parts[1] && parts[2] === 'versionen') await versionsView(page, parts[1]);
  else if (parts[0] === 'daten' && parts[1]) await datasetView(page, parts[1], poll);
  else if (parts[0] === 'training' && parts[1] === 'neu') await trainSetup(page, query);
  else if (parts[0] === 'training' && parts[1]) await jobView(page, parts[1], poll);
  else if (parts[0] === 'vergleich') await compareView(page, parts[1] || '', query, poll);
  else if (parts[0] === 'mischen') await mergeView(page, query);
  else if (parts[0] === 'nacht') await nightView(page, poll);
  else if (parts[0] === 'autopilot' && (!parts[1] || parts[1] === 'neu')) await autopilotSetup(page, query);
  else if (parts[0] === 'autopilot') await autopilotView(page, parts[1], poll);
  else if (parts[0] === 'arena') await arenaView(page, query, poll);
  else if (parts[0] === 'tests' && parts[1]) await testDetail(page, parts[1], poll);
  else if (parts[0] === 'tests') await testsView(page, query, poll);
  else await overview(page, poll);
  return cleanup;
}

// --- Bausteine ------------------------------------------------------------------------------------
// Training levels, methods and durations come from the server's tables (aegis/finetune/service.py PRESETS and DURATIONS,
// catalog.py METHODS); they are translated by key and fall back to the label as sent.
const presetLabel = (key, label) => t(`ftpreset.${key}`, null, label);
const presetHint = (key, hint) => t(`ftpreset.${key}.hint`, null, hint);
const methodLabel = (key, label) => t(`ftmethod.${key}`, null, label);
const methodHint = (key, hint) => t(`ftmethod.${key}.hint`, null, hint);
// States and phases of a training (service.py STATUS_LABELS, PHASE_LABELS; the autopilot uses the same state words)
const statusLabel = (item) => t(`ftstatus.${item.status}`, null, item.status_label);
const phaseLabel = (item) => (item.phase ? t(`ftphase.${item.phase}`, null, item.phase_label) : item.phase_label);

function head(title, text, ...actions) {
  return h('div', { class: 'page-head' },
    h('div', {}, h('h1', {}, title), text ? h('p', { class: 'muted' }, text) : null),
    actions.length ? h('div', { class: 'ft-actions' }, actions) : null);
}

function back(href, label) {
  return h('a', { class: 'back', href }, icon('chevron', 14), label);
}

function memBar(fit) {
  const max = Math.max(fit.usable_gb, fit.need_gb) * 1.05 || 1;
  return h('div', { class: `ft-mem ${fit.level}`, title: t('ft.brauchtNutzbar', { gb: gb(fit.need_gb), gb2: gb(fit.usable_gb) }) },
    h('i', { style: { width: `${Math.min(100, (fit.need_gb / max) * 100)}%` } }),
    h('b', { style: { left: `${Math.min(100, (fit.usable_gb / max) * 100)}%` } }));
}

function lossChart(progress, { height = 190, mini = false, reading = 0 } = {}) {
  const train = progress.train || [];
  const val = progress.val || [];
  const all = [...train, ...val];
  const W = 640;
  const H = height;
  const pad = mini ? 4 : 34;
  if (all.length < 2) {
    return h('div', { class: 'ft-chart empty', style: { height: `${H}px` } }, mini ? '' : t('ft.dieLernkurveErscheintNach'));
  }
  const xMax = Math.max(progress.iters || 0, ...all.map((p) => p[0])) || 1;
  const yMin = Math.min(...all.map((p) => p[1]));
  const yMax = Math.max(...all.map((p) => p[1]));
  const span = yMax - yMin || 1;
  const x = (v) => pad + (v / xMax) * (W - pad - 8);
  const y = (v) => 8 + (1 - (v - yMin) / span) * (H - 16 - (mini ? 0 : 18));
  const path = (pts) => pts.map((p, i) => `${i ? 'L' : 'M'}${x(p[0]).toFixed(1)},${y(p[1]).toFixed(1)}`).join(' ');
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
  svg.setAttribute('preserveAspectRatio', 'none');
  svg.setAttribute('role', 'img');
  svg.setAttribute('aria-label', t('ft.lernkurveVerlustVonAuf', { yMax: yMax.toFixed(2), v2: (train.at(-1) || all.at(-1))[1].toFixed(2) }));
  const add = (tag, attrs) => { const el = document.createElementNS(ns, tag); for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v); svg.append(el); return el; };
  if (!mini && reading) {
    add('rect', { x: pad, y: 8, width: Math.max(1, x(Math.min(reading, xMax)) - pad), height: H - 26, class: 'reading' });
    add('text', { x: pad + 6, y: H - 24, class: 'tick' }).textContent = t('read.phase');
  }
  if (!mini) {
    for (let i = 0; i <= 3; i += 1) {
      const v = yMin + (span * i) / 3;
      add('line', { x1: pad, x2: W - 8, y1: y(v), y2: y(v), class: 'grid' });
      add('text', { x: pad - 6, y: y(v) + 4, class: 'tick', 'text-anchor': 'end' }).textContent = v.toFixed(2);
    }
    add('text', { x: W - 8, y: H - 2, class: 'tick', 'text-anchor': 'end' }).textContent = t('ft.schritt', { xMax });
    add('text', { x: pad, y: H - 2, class: 'tick' }).textContent = '0';
  }
  if (train.length > 1) {
    const area = `${path(train)} L${x(train.at(-1)[0])},${H - (mini ? 0 : 18)} L${x(train[0][0])},${H - (mini ? 0 : 18)} Z`;
    add('path', { d: area, class: 'area' });
    add('path', { d: path(train), class: 'train' });
  }
  if (val.length) {
    if (val.length > 1) add('path', { d: path(val), class: 'val' });
    if (!mini) val.forEach((p) => add('circle', { cx: x(p[0]), cy: y(p[1]), r: 3.5, class: 'val-dot' }));
  }
  if (!mini && progress.best) {
    const [bx, by] = progress.best;
    add('line', { x1: x(bx), x2: x(bx), y1: 8, y2: H - 18, class: 'best-line' });
    add('circle', { cx: x(bx), cy: y(by), r: 6, class: 'best-dot' });
    add('text', { x: Math.min(x(bx) + 8, W - 90), y: 20, class: 'tick best-label' }).textContent = t('ft.besterStand', { bx });
  }
  return h('div', { class: `ft-chart ${mini ? 'mini' : ''}`, style: { height: `${H}px` } }, svg);
}

function ring(percent, label) {
  const r = 52;
  const c = 2 * Math.PI * r;
  return h('div', { class: 'ft-ring', html: `<svg viewBox="0 0 120 120" aria-hidden="true"><circle cx="60" cy="60" r="${r}" class="track"/><circle cx="60" cy="60" r="${r}" class="bar" stroke-dasharray="${c}" stroke-dashoffset="${c * (1 - percent / 100)}"/></svg>` },
    h('div', {}, h('strong', {}, `${Math.round(percent)} %`), h('span', {}, label)));
}

function statusBadge(job) {
  const busy = job.status === 'laeuft';
  return h('span', { class: `badge ft-status ${STATUS_CLASS[job.status] || ''}` }, busy ? h('span', { class: 'spinner' }) : null, statusLabel(job));
}

// --- Übersicht ------------------------------------------------------------------------------------
async function overview(page, poll) {
  let meta = await get('/finetune/meta');
  const body = h('div', { class: 'ft-body' });
  page.append(head(t('ft.feintuning'), t('ft.eigeneLokaleModelleTrainieren'),
    h('a', { class: 'btn primary', href: '#/feintuning/neu' }, icon('plus', 16), t('ft.neuerDatensatz'))), body);

  function draw() {
    clear(body, hardwareHero(meta, reload), autopilotSection(meta), modelsSection(meta), exemplarsSection(meta), jobsSection(meta), evaluationSection(), datasetsSection(meta), presetsSection(meta.dataset_presets || []));
  }
  async function reload() { meta = await get('/finetune/meta'); draw(); }
  draw();
  poll(async () => {
    if (meta.tools_job?.state === 'laeuft' || meta.jobs.some((j) => j.status === 'laeuft') || meta.datasets.some((d) => d.generating) || (meta.autopilot || []).some((r) => r.status === 'laeuft')
      || meta.devices.some((d) => d.remote && d.tools === 'einrichten')) { meta = await get('/finetune/meta'); whenDropdownsClosed(draw); }
  }, 2500);
}

function hardwareHero(meta, reload) {
  const hw = meta.hardware;
  const cap = meta.capability;
  const tools = meta.tools || {};
  const job = meta.tools_job || {};
  const facts = [
    [t('ft.chip'), hw.chip || '–'], [t('ft.arbeitsspeicher'), hw.ram_gb ? gb(hw.ram_gb) : '–'],
    [t('ft.fuerKINutzbar'), hw.vram_gb ? gb(hw.vram_gb) : '–'], [t('ft.bandbreite'), hw.bandwidth_gbs ? t('ft.gbS', { bandwidth_gbs: hw.bandwidth_gbs }) : '–'],
  ];
  let toolLine;
  const pc = meta.this_pc;
  if (pc) toolLine = thisPcLine(pc, meta, reload);
  else if (!cap.can_train) toolLine = null;
  else if (job.state === 'laeuft') {
    toolLine = h('div', { class: 'ft-tools run' }, h('span', { class: 'spinner' }), h('div', {}, h('strong', {}, t('ft.werkzeugeWerdenEingerichtet')), h('small', {}, job.step || '')));
  } else if (tools.ready) {
    toolLine = h('div', { class: 'ft-tools ok' }, icon('check', 16), h('div', {}, h('strong', {}, t('ft.bereitZumTrainingMlx', { version: tools.version })),
      h('small', {}, `${tools.size_mb ? `${num(tools.size_mb)} MB` : ''}${tools.weights?.length ? tn('ft.basismodellGeladen', tools.weights.length) : ''}`)),
    meta.is_admin ? h('button', { class: 'btn small', type: 'button', onClick: () => toolsDialog(meta, reload) }, icon('settings', 14), t('ft.verwalten')) : null);
  } else {
    toolLine = h('div', { class: 'ft-tools' }, icon('download', 16), h('div', {}, h('strong', {}, t('ft.werkzeugeFehlenNoch')),
      h('small', {}, job.state === 'fehler' ? job.error : t('ft.einmaligEtwa250MB'))),
    meta.is_admin ? h('button', {
      class: 'btn primary small', type: 'button',
      onClick: async () => { try { await post('/finetune/tools'); await reload(); } catch (error) { toast(error.message, 'error'); } },
    }, t('ft.jetztEinrichten')) : h('small', { class: 'muted' }, t('ft.richtetEinAdministratorEin')));
  }
  const others = meta.devices.filter((d) => !d.here && !d.remote);
  const rigs = meta.devices.filter((d) => d.remote && !d.here);
  return h('section', { class: `ft-hero glass ${cap.can_train ? 'yes' : 'no'}` },
    h('div', { class: 'ft-hero-main' },
      h('div', { class: 'ft-chip-icon' }, icon('cpu', 30)),
      h('div', { class: 'ft-hero-text' },
        h('span', { class: 'ft-eyebrow' }, pc ? t('ft.dieserPC') : hw.apple_silicon ? t('ft.dieserMac') : t('ft.dieserRechner')),
        h('h2', {}, cap.can_train ? t('ft.kannFeintunen') : t('ft.kannSelbstNichtFeintunen')),
        h('p', {}, cap.reason),
        meta.plan_on && meta.plan_on !== 'hier' ? h('p', { class: 'ft-plan-on' }, icon('monitor', 14), t('ft.empfehlungenBerechnetFuer', { plan_on: meta.plan_on })) : null)),
    h('div', { class: 'ft-facts' }, facts.map(([k, v]) => h('div', {}, h('span', {}, k), h('strong', {}, v)))),
    toolLine,
    others.length ? h('div', { class: 'ft-devices' }, others.map((d) => h('span', { class: `ft-device ${d.online ? 'on' : ''}` },
      h('i'), d.name, h('small', {}, d.can_train ? (d.tools === 'bereit' ? t('ft.deviceTrains') : t('ft.werkzeugeFehlen')) : t('ft.keinTraining'), ' · ', d.online ? 'online' : relTime(d.last_seen))))) : null,
    rigs.length ? h('div', { class: 'ft-rigs' }, rigs.map((d) => rigRow(d, meta, reload)), spreadRow(meta)) : null);
}

// Windows-App: der PC trainiert selbst – Ægis richtet alles ein, kein zweites Programm
function thisPcLine(pc, meta, reload) {
  if (pc.can_enable) {
    return h('div', { class: 'ft-tools' }, icon('bolt', 16), h('div', {}, h('strong', {}, t('ft.trainingAufDiesemPC')), h('small', {}, t('ft.einschaltenGenuegtGisRichtet'))),
      meta.is_admin ? h('button', {
        class: 'btn primary small', type: 'button',
        onClick: async (e) => { e.target.disabled = true; try { await put('/lokal/dieser-pc', { enabled: true }); toast(t('ft.trainingAufDiesemPC2')); await reload(); } catch (error) { toast(error.message, 'error'); e.target.disabled = false; } },
      }, t('ft.einschalten')) : null);
  }
  if (!pc.device) return h('div', { class: 'ft-tools run' }, h('span', { class: 'spinner' }), h('div', {}, h('strong', {}, t('ft.wirdVorbereitet')), h('small', {}, t('ft.gisStartetDasTraining'))));
  if (pc.busy) return h('div', { class: 'ft-tools run' }, h('span', { class: 'spinner' }), h('div', {}, h('strong', {}, t('ft.trainiertGerade')), h('small', {}, (meta.jobs.find((j) => j.id === pc.busy) || {}).name || '')));
  if (pc.ready) return h('div', { class: 'ft-tools ok' }, icon('check', 16), h('div', {}, h('strong', {}, t('ft.bereitZumTrainingPyTorch')), h('small', {}, t('ft.trainiertDirektAufDiesem'))));
  if (pc.tools === 'einrichten') return h('div', { class: 'ft-tools run' }, h('span', { class: 'spinner' }), h('div', {}, h('strong', {}, t('ft.trainingWirdEingerichtet')), h('small', {}, (pc.tools_lines || []).slice(-1)[0] || t('ft.pytorchMitCUDAEinmalig'))));
  return h('div', { class: 'ft-tools' }, icon('download', 16), h('div', {}, h('strong', {}, t('ft.trainingEinmaligEinrichten')),
    h('small', {}, pc.tools_error || t('ft.pytorchMitCUDAEinmalig2'))),
  meta.is_admin ? h('button', {
    class: 'btn primary small', type: 'button',
    onClick: async (e) => { e.target.disabled = true; try { await post(`/finetune/rechner/${encodeURIComponent(pc.device)}/tools`); toast(t('ft.trainingWirdEingerichtet2')); await reload(); } catch (error) { toast(error.message, 'error'); e.target.disabled = false; } },
  }, t('ft.jetztEinrichten')) : null);
}

// Dasselbe Modell überall: fertige Modelle kommen von selbst auf Mac und PC
function spreadRow(meta) {
  const text = h('div', { class: 'ft-spread-text' }, h('strong', {}, t('ft.fertigeModelleAufAllen')),
    h('small', {}, t('ft.wasAufDemMac')));
  const box = h('input', {
    type: 'checkbox', checked: meta.spread, disabled: meta.is_admin ? null : true,
    onChange: async (e) => {
      try { await put('/settings', { finetune_spread: e.target.checked }); meta.spread = e.target.checked; toast(e.target.checked ? t('ft.fertigeModelleKommenJetzt') : t('ft.modelleBleibenAufDem')); } catch (error) { toast(error.message, 'error'); e.target.checked = !e.target.checked; }
    },
  });
  return h('label', { class: 'ft-spread' }, h('span', { class: 'ft-rig-icon' }, icon('layers', 20)), text, h('span', { class: 'switch' }, box, h('i')));
}

// Ægis KI-Rechner (PC mit NVIDIA): trainiert parallel zum Mac
function rigRow(d, meta, reload) {
  const busyJob = d.busy ? meta.jobs.find((j) => j.id === d.busy) : null;
  let state;
  let action = null;
  if (!d.online) state = t('ft.offlineZuletzt', { last_seen: relTime(d.last_seen) });
  else if (!d.can_train) state = d.reason || t('ft.kannNichtTrainieren');
  else if (busyJob || d.busy) state = t('ft.trainiert', { v1: busyJob?.name || t('ft.einTraining') });
  else if (d.tools === 'bereit') state = t('ft.bereitTrainiertParallelZu');
  else if (d.tools === 'einrichten') state = (d.tools_lines || []).slice(-1)[0] || t('ft.werkzeugeWerdenEingerichtet');
  else {
    state = d.tools_error || t('ft.trainingNochNichtEingerichtet');
    action = meta.is_admin ? h('button', {
      class: 'btn primary small', type: 'button',
      onClick: async (e) => {
        e.target.disabled = true;
        try { await post(`/finetune/rechner/${encodeURIComponent(d.id)}/tools`); toast(t('ft.richtetDieWerkzeugeEin', { name: d.name })); await reload(); } catch (error) { toast(error.message, 'error'); e.target.disabled = false; }
      },
    }, icon('download', 14), t('ft.einrichten')) : h('small', { class: 'muted' }, t('ft.richtetEinAdministratorEin'));
  }
  const cls = !d.online ? 'off' : d.busy ? 'run' : d.tools === 'bereit' ? 'ok' : d.tools === 'einrichten' ? 'run' : '';
  return h('div', { class: `ft-rig ${cls}` },
    h('div', { class: 'ft-rig-icon' }, icon('server', 20)),
    h('div', { class: 'ft-rig-text' },
      h('strong', {}, d.name, h('span', { class: 'pill' }, t('ft.pcMitNVIDIA'))),
      h('small', {}, [d.gpu, d.vram_gb ? gb(d.vram_gb) : ''].filter(Boolean).join(' · ') || 'NVIDIA'),
      h('span', { class: 'ft-rig-state' }, d.tools === 'einrichten' || d.busy ? h('span', { class: 'spinner' }) : null, state)),
    action,
    d.tools === 'bereit' && d.online && !d.busy ? h('a', { class: 'btn small', href: `#/feintuning/training/neu?rechner=${encodeURIComponent(d.id)}` }, icon('play', 13), t('ft.hierTrainieren')) : null);
}

// Fenster laufen über modal() aus ui.js: am Handy ein Blatt mit Griff und X, Wegtippen/Wegziehen schließt (UI-Richtlinie)
function toolsDialog(meta, reload) {
  const tools = meta.tools;
  let close = () => {};
  ({ close } = sheet({
    title: t('ft.feintuningWerkzeuge'),
    body: [
      h('p', { class: 'muted' }, t('ft.mlxLmMB', { version: tools.version, size_mb: num(tools.size_mb), python: tools.python })),
      h('h3', {}, t('ft.geladeneBasismodelle')),
      tools.weights.length ? h('div', { class: 'ft-weights' }, tools.weights.map((w) => h('div', { class: 'ft-weight' },
        h('span', {}, h('strong', {}, w.label), h('small', {}, w.repo)), h('span', {}, gb(w.size_gb)),
        h('button', {
          class: 'icon-btn', type: 'button', title: t('common.delete'),
          onClick: async () => { await del(`/finetune/weights?repo=${encodeURIComponent(w.repo)}`); close(); await reload(); toast(t('ft.trainingsgewichteGeloescht')); },
        }, icon('trash', 15))))) : h('p', { class: 'muted' }, t('ft.nochKeine')),
      h('p', { class: 'field-help' }, t('ft.fertigeModelleImLokal'))],
    actions: [
      {
        label: t('ft.allesEntfernen'), kind: 'danger',
        run: async () => {
          if (!await confirmDialog(t('ft.werkzeugeEntfernen'), t('ft.mlxLmUndAlle'), t('ft.entfernen'))) return false;
          const r = await del('/finetune/tools');
          toast(t('ft.mbFreigegeben', { freed_mb: num(r.freed_mb) }));
          await reload();
          return true;
        },
      },
      { label: t('common.close') }],
  }));
}

function modelCard(m, extra = null, onPick = null, selected = false) {
  const [fitText, fitClass] = FIT[m.fit.level];
  const tag = onPick ? 'button' : 'div';
  return h(tag, {
    class: `ft-model glass ${m.fit.level} ${m.recommended ? 'rec' : ''} ${selected ? 'selected' : ''}`, type: onPick ? 'button' : null,
    disabled: onPick && m.fit.level === 'zu_gross' ? true : null, onClick: onPick ? () => onPick(m) : null, 'aria-pressed': onPick ? String(selected) : null,
  },
    h('div', { class: 'ft-model-top' }, h('span', { class: 'pill' }, m.family), m.recommended ? h('span', { class: 'ft-rec' }, t('ft.empfohlen')) : null,
      m.installed ? h('span', { class: 'ft-have', title: m.installed.text }, icon('check', 12), m.installed.weights ? t('ft.trainingsbereit') : t('ft.heruntergeladen')) : null,
      h('span', { class: `ft-fit ${fitClass}` }, fitText)),
    h('strong', {}, m.label),
    h('div', { class: 'ft-model-meta' }, h('span', {}, t('ft.mrdParameter', { params_b: m.params_b.toLocaleString(locale()) })), h('span', {}, gb(m.weights_gb)), stars(m.german)),
    memBar(m.fit),
    h('div', { class: 'ft-model-speed' },
      h('span', {}, icon('bolt', 13), m.fit.level === 'zu_gross' ? t('ft.nichtMoeglich') : t('ft.tokensSImTraining', { tokens_per_sec: num(m.fit.tokens_per_sec) })),
      h('span', {}, m.license)),
    extra || h('p', {}, m.note));
}

// Schon heruntergeladene Modelle stehen vorn (Server sortiert) – eine Trennzeile macht die Gruppen sichtbar.
function withGroups(models, card) {
  const have = models.filter((m) => m.installed).length;
  if (!have || have === models.length) return models.map(card);
  return [h('div', { class: 'ft-models-group' }, icon('check', 14), t('ft.schonAufIhrenRechnern', { have })),
    ...models.slice(0, have).map(card),
    h('div', { class: 'ft-models-group' }, icon('download', 14), t('ft.weitereBasismodelleWerdenBeim')),
    ...models.slice(have).map(card)];
}

// A drawn screen with the target frame and the clicks (roadmap T16). Positions in percent, so it fits every size.
function clickScreen(url, spot, label) {
  const at = (x, y) => ({ left: `${(100 * x) / spot.breite}%`, top: `${(100 * y) / spot.hoehe}%` });
  const screen = () => h('div', { class: 'ft-klick-screen', style: { aspectRatio: `${spot.breite} / ${spot.hoehe}` } },
    h('img', { src: url, alt: label, loading: 'lazy' }),
    spot.box ? h('i', { class: 'box', style: { ...at(spot.box[0], spot.box[1]), width: `${(100 * spot.box[2]) / spot.breite}%`, height: `${(100 * spot.box[3]) / spot.hoehe}%` } }) : null,
    spot.vorher?.punkt ? h('i', { class: 'dot before', style: at(...spot.vorher.punkt) }) : null,
    spot.nachher?.punkt ? h('i', { class: 'dot after', style: at(...spot.nachher.punkt) }) : null);
  const reason = { fehlt: t('fttech.klickMissing'), gesperrt: t('fttech.klickLocked') }[spot.grund];
  return h('button', { type: 'button', class: 'ft-klick-open', 'aria-label': t('fttech.klickLarge'), onClick: () => sheet({ title: label, sheetClass: 'ft-klick-modal', body: [screen(), reason ? h('p', { class: 'muted' }, reason) : null], actions: [{ label: t('common.close') }] }) },
    screen(), reason ? h('small', {}, reason) : null);
}

function modelsSection(meta) {
  const hw = meta.plan_hardware || meta.hardware;
  const models = meta.models.filter((m) => !m.images || m.fit.level !== 'zu_gross' || m.installed); // models that see need a PC with an NVIDIA card
  const ok = models.filter((m) => m.fit.level !== 'zu_gross').length;
  return h('section', { class: 'ft-section' },
    h('h2', { class: 'section-title' }, icon('layers', 18), t('ft.welchesModellPasst'),
      h('small', {}, hw.apple_silicon ? t('ft.vonBasismodellenTrainierbarMit', { ok, modelsCount: models.length, gb: gb(hw.ram_gb) })
        : hw.vram_gb && ok ? t('ft.vonBasismodellenTrainierbarMit2', { ok, modelsCount: models.length, gb: gb(hw.vram_gb) }) : t('ft.nochKeinRechnerZum'))),
    h('p', { class: 'muted ft-note' }, t('ft.feintuningBringtEinemModell')),
    h('div', { class: 'ft-models' }, withGroups(models, (m) => modelCard(m))));
}

function jobCard(job) {
  const p = job.progress || {};
  const dl = isDownloading(job) ? p.download : null;
  const percent = dl ? dlPercent(dl) : p.iters ? Math.min(100, (100 * (p.iteration || 0)) / p.iters) : 0;
  return h('a', { class: `ft-job glass ${job.status}`, href: `#/feintuning/training/${job.id}` },
    h('div', { class: 'ft-job-top' }, statusBadge(job), h('time', {}, relTime(job.finished_at || job.started_at || job.created_at))),
    h('strong', {}, job.name),
    job.params?.exemplar ? h('span', { class: 'ft-job-exemplar', title: t('ft.trainingGehoertNurZu') }, icon('layers', 12), t('ft.fuerText', { exemplarName: exemplarName(job) })) : null,
    h('span', { class: 'ft-job-sub' }, `${job.base_label} · ${job.method_label || t('ft.lora2')} · ${job.dataset_name}`),
    job.device_name || job.target_name ? h('span', { class: `ft-job-where ${job.remote ? 'rig' : ''}` }, icon(job.remote || (job.params?.target || '').startsWith('rechner:') ? 'server' : 'monitor', 12), job.device_name || job.target_name) : null,
    (p.train || []).length > 1 ? lossChart(p, { height: 54, mini: true }) : null,
    job.status === 'laeuft' ? h('div', { class: 'ft-progress' }, h('i', { style: { width: `${percent}%` } })) : null,
    h('span', { class: 'ft-job-foot' },
      dl ? t('ft.basismodell2', { repoShort: repoShort(dl.repo), v2: dl.total_bytes ? `${bytes(dl.bytes)} / ${bytes(dl.total_bytes)}` : t('ft.datei', { done: dl.done, total: dl.total }), v3: dl.speed ? ` · ${rate(dl.speed)}` : '', v4: dl.eta ? t('ft.noch', { minutes: minutes(dl.eta) }) : '' })
        : job.status === 'laeuft' ? `${job.finish_mode === 'beenden' ? t('ft.wirdBeendet') : ''}${phaseLabel(job)}${p.eta ? t('ft.noch', { minutes: minutes(p.eta) }) : ''}`
        : job.status === 'fertig' ? (job.result?.deployed ? [icon('check', 13), job.model_label ? t('ft.ollama', { model_label: job.model_label, model_name: job.model_name }) : ` ollama:${job.model_name}`] : t('ft.fertigNochNichtBereitgestellt'))
          : job.status === 'wartet' ? (job.waiting || t('ft.startetSobaldEinPassender')) : job.error || statusLabel(job)),
    job.result?.eval ? h('span', { class: 'ft-job-score' }, h('b', { class: scoreClass(job.result.eval.before) }, job.result.eval.before), icon('chevron', 11), h('b', { class: scoreClass(job.result.eval.after) }, job.result.eval.after), t('ft.punkte')) : null);
}

// Eigene Exemplare (2026-11-30): Jedes Exemplar aus „Lokale KI“ trainiert für sich – eigene Trainings, eigenes Ergebnis
let exemplarNames = {};
const exemplarName = (job) => exemplarNames[job.params?.exemplar] || job.params?.exemplar_label || job.params?.exemplar;
let jobFilter = '';

function exemplarsSection(meta) {
  exemplarNames = Object.fromEntries((meta.exemplars || []).map((e) => [e.name, e.label]));
  if (!(meta.exemplars || []).length) return null;
  return h('section', { class: 'ft-section' },
    h('h2', { class: 'section-title' }, icon('layers', 18), t('ft.eigeneExemplare'), h('small', {}, t('ft.jedesTrainiertFuerSich'))),
    h('div', { class: 'ft-exemplars' }, meta.exemplars.map((e) => h('div', { class: `ft-exemplar glass ${e.trained ? 'trained' : 'fresh'}` },
      h('div', { class: 'ft-exemplar-head' }, h('strong', {}, e.label), h('code', {}, e.name)),
      h('span', { class: 'small muted' }, `aus ${e.base_label}`),
      e.trained ? h('span', { class: 'ft-ex-state trained' }, icon('pen', 12), e.datasets?.length ? t('ft.trainiert2', { datasets: e.datasets.join(', ') }) : t('ft.trainedState'))
        : h('span', { class: 'ft-ex-state fresh' }, icon('spark', 12), t('ft.frischOhneTraining')),
      h('span', { class: 'small muted' }, e.jobs ? `${e.jobs} ${e.jobs > 1 ? t('ft.eigeneTrainings') : t('ft.eigenesTraining')}` : t('ft.nochKeineTrainings')),
      h('div', { class: 'ft-exemplar-actions' },
        h('a', { class: 'btn small primary', href: `#/feintuning/training/neu?exemplar=${encodeURIComponent(e.name)}` }, icon('play', 13), t('ft.trainieren')),
        e.jobs ? h('button', { class: 'btn small', type: 'button', onClick: (ev) => { jobFilter = e.name; ev.target.closest('.ft-section').parentElement.querySelector('.ft-jobs-section')?.replaceWith(jobsSection(meta)); } }, icon('pulse', 13), t('ft.trainings')) : null)))));
}

function jobsSection(meta) {
  if (!meta.jobs.length) return null;
  const groups = [...new Set(meta.jobs.map((j) => j.params?.group_id).filter(Boolean))];
  const owners = [...new Set(meta.jobs.map((j) => j.params?.exemplar).filter(Boolean))];
  if (jobFilter && !owners.includes(jobFilter) && jobFilter !== '-') jobFilter = '';
  const shown = meta.jobs.filter((j) => !jobFilter || (jobFilter === '-' ? !j.params?.exemplar : j.params?.exemplar === jobFilter));
  const section = h('section', { class: 'ft-section ft-jobs-section' },
    h('h2', { class: 'section-title' }, icon('pulse', 18), t('ft.trainings'), h('small', {}, `${shown.length}`),
      groups.map((g) => h('a', { class: 'btn small ft-cmp-link', href: `#/feintuning/vergleich/${g}` }, icon('chart', 14), t('ft.vergleich', { v1: meta.jobs.find((j) => j.params?.group_id === g).name.split(' – ')[0] }))),
      nightLink(meta), mergePartners(meta.jobs).length ? mergeLink() : null),
    owners.length ? h('div', { class: 'filter-chips ft-job-filter' }, [['', t('ft.alle')], ...owners.map((o) => [o, exemplarNames[o] || o]), ['-', t('ft.ohneExemplar')]].map(([key, label]) => h('button', {
      type: 'button', class: `filter-chip ${jobFilter === key ? 'on' : ''}`,
      onClick: () => { jobFilter = key; section.replaceWith(jobsSection(meta)); },
    }, label))) : null,
    shown.length ? h('div', { class: 'ft-jobs' }, shown.map(jobCard)) : h('p', { class: 'muted small' }, t('ft.fuerDiesesExemplarGibt')));
  return section;
}

function presetsSection(items) {
  const hubCard = h('article', { class: 'ft-preset ft-preset-hub glass' },
    h('div', { class: 'ft-preset-top' }, h('span', { class: 'ft-kind frei' }, icon('download', 18)), h('strong', {}, t('ft.oeffentlicheDatensaetze'))),
    h('p', {}, t('ft.tausendeFreiVerfuegbareDatensaetze')),
    h('div', { class: 'ft-preset-foot' }, h('small', {}, t('ft.suchenAnsehenUebernehmen')),
      h('button', { class: 'btn primary small', type: 'button', onClick: () => hubDialog({ onStarted: (d) => navigate(`#/feintuning/daten/${d.id}`) }) }, icon('search', 14), t('ft.durchsuchen'))));
  return h('section', { class: 'ft-section' },
    h('h2', { class: 'section-title' }, icon('spark', 18), t('ft.fertigeDatensaetze'), h('small', {}, t('ft.uebernehmenUndSofortTrainieren'))),
    h('div', { class: 'ft-presets-grid' }, hubCard, items.map((p) => {
      const btn = h('button', { class: 'btn primary small', type: 'button' }, icon('plus', 14), t('ft.uebernehmen'));
      // Große Vorlagen (OSINT): Umfang wählbar – die Zahl der Beispiele wächst mit
      let size = p.default_size || '';
      const info = h('small', {});
      const drawInfo = () => {
        const chosen = (p.sizes || []).find((x) => x.key === size);
        const factor = chosen ? chosen.examples / p.examples : 1;
        clear(info, t('ft.beispieleTestfragen', { v1: num(chosen ? chosen.examples : p.examples), v2: p.flows ? t('ft.werkzeugAblaeufe', { v1: num(Math.round(p.flows * factor)) }) + (p.images ? t('ft.mitBild', { v1: num(Math.round(p.images * factor)) }) : ')') : '', tests: num(p.tests) }));
      };
      const sizes = p.sizes ? h('div', { class: 'segmented ft-preset-sizes', role: 'radiogroup', 'aria-label': t('ft.umfang') }, p.sizes.map((x) => h('button', {
        type: 'button', role: 'radio', title: x.hint, 'aria-checked': String(x.key === size), class: x.key === size ? 'active' : '',
        onClick: (e) => { size = x.key; e.currentTarget.parentNode.querySelectorAll('button').forEach((b) => { b.classList.toggle('active', b === e.currentTarget); b.setAttribute('aria-checked', String(b === e.currentTarget)); }); drawInfo(); },
      }, x.label))) : null;
      drawInfo();
      btn.addEventListener('click', async () => {
        btn.disabled = true;
        const label = btn.lastChild.textContent;
        if (size) btn.lastChild.textContent = t('ft.wirdErzeugt');
        try {
          const d = await post(`/finetune/presets/${p.key}`, size ? { size } : {});
          toast(t('ft.uebernommenBeispieleTestfragen', { name: d.name, examples: num(d.examples), v3: d.images ? t('ft.mitBild2', { images: num(d.images) }) : '', tests: num(d.tests) }));
          navigate(`#/feintuning/daten/${d.id}`);
        } catch (error) { toast(error.message, 'error'); btn.disabled = false; btn.lastChild.textContent = label; }
      });
      return h('article', { class: `ft-preset glass ${p.sizes ? 'wide' : ''}` },
        h('div', { class: 'ft-preset-top' }, h('span', { class: `ft-kind ${p.kind}` }, icon(p.icon || KIND_ICONS[p.kind] || 'edit', 18)), h('strong', {}, p.name)),
        h('p', {}, p.description),
        sizes,
        h('div', { class: 'ft-preset-foot' }, info, btn));
    })));
}

function datasetsSection(meta) {
  const templates = Object.entries(meta.kinds).map(([kind, k]) => h('a', { class: 'ft-template glass', href: `#/feintuning/neu?art=${kind}` },
    h('span', { class: `ft-kind ${kind}` }, icon(KIND_ICONS[kind], 20)), h('strong', {}, k.label), h('p', {}, k.hint)));
  return h('section', { class: 'ft-section' },
    h('h2', { class: 'section-title' }, icon('table', 18), t('ft.datensaetze'), meta.datasets.length ? h('small', {}, `${meta.datasets.length}`) : null),
    meta.datasets.length ? h('div', { class: 'ft-datasets' }, meta.datasets.map((d) => h('a', { class: 'ft-dataset glass', href: `#/feintuning/daten/${d.id}` },
      h('span', { class: `ft-kind ${d.kind}` }, icon(KIND_ICONS[d.kind] || 'edit', 18)),
      h('div', {}, h('strong', {}, d.name), h('small', {}, t('ft.vonBeispielenFreigegeben', { kind_label: d.kind_label, approved: num(d.approved), examples: num(d.examples), v4: d.sensitive ? t('ft.sensibel') : '' }))),
      d.generating ? h('span', { class: 'badge pending' }, h('span', { class: 'spinner' }), t('ft.erzeugt')) : h('span', { class: 'ft-tokens' }, t('ft.tokens', { tokens: num(d.stats.tokens) }))))) : null,
    h('h3', { class: 'ft-subtitle' }, meta.datasets.length ? t('ft.neuAnlegen') : t('ft.womitSollIhrModell')),
    h('div', { class: 'ft-templates' }, templates));
}

// Dialog mit OK/Abbrechen; onOk() === false hält ihn offen.
function modal(title, bodyNodes, okLabel, onOk) {
  return sheet({ title, body: bodyNodes, sheetClass: 'ft-modal', actions: [{ label: t('common.cancel') }, { label: okLabel, kind: 'primary', run: () => onOk() }] });
}

// Öffentliche Datensätze von Hugging Face suchen, ansehen und übernehmen – in einen bestehenden oder neuen Datensatz.
// Seit 0.58 auch Werkzeug-Abläufe (Hermes, xLAM, ToolACE, Toucan …) und Recherche-Verläufe – fremde Werkzeugnamen
// lassen sich Ægis-Werkzeugen zuordnen, damit das Modell die Werkzeuge lernt, die es in Ægis wirklich aufruft.
const AMOUNTS = [100, 500, 1000, 2000, 5000, 10000, 20000, 50000];
const LENGTHS = [[2048, '2.048'], [4096, '4.096'], [8192, '8.192'], [16384, '16.384']];
const TARGET_LABELS = lazy(() => ({ web_search: t('ft.websucheWebSearch'), fetch_webpage: t('ft.webseiteAbrufenFetchWebpage'), osint_domain: t('ft.osintDomain'), osint_ip: t('ft.osintIPAdresse'), osint_sanctions: t('ft.osintSanktionslisten'), osint_company: t('ft.osintFirma'), osint_person: t('ft.osintPerson'), calculate: t('ft.rechnerCalculate'), search_knowledge: t('ft.wissenssuche'), date_calculate: t('ft.datumsrechner'), deep_research: t('ft.tiefenrecherche') }));
const KIND_FIELDS = lazy(() => ({ pair: [['frage', t('ft.frage')], ['antwort', t('ft.antwort')], ['system', t('ft.systemanweisungOptional')]], chat: [['verlauf', t('ft.verlauf')], ['werkzeuge', t('ft.werkzeugeOptional')], ['system', t('ft.systemanweisungOptional')]], xlam: [['frage', t('ft.frage')], ['aufrufe', t('ft.aufrufe')], ['werkzeuge', t('ft.werkzeugeOptional')]], tags: [['frage', t('ft.frage')], ['antwort', t('ft.verlaufMitTags')]], glaive: [['verlauf', t('ft.chatText')], ['system', t('ft.systemtextMitWerkzeugen')]] }));
function hubDialog({ datasetId = '', onStarted } = {}) {
  let close = () => {};
  const input = h('input', { type: 'search', placeholder: t('ft.zBFunctionCalling'), 'aria-label': t('ft.datensaetzeSuchen') });
  const german = h('input', { type: 'checkbox', checked: false });
  const chips = h('div', { class: 'ft-hub-chips' });
  const tips = h('div', { class: 'ft-hub-tips' });
  const results = h('div', { class: 'ft-hub-results' });
  const view = h('div', {});
  let last = null;
  let tipData = null;
  const state = { amount: 500 };

  async function search(q) {
    if (q !== undefined) input.value = q;
    clear(results, h('div', { class: 'ft-hub-wait' }, h('span', { class: 'spinner' }), t('ft.sucheAufHuggingFace')));
    try {
      last = await get(`/finetune/hub/search?q=${encodeURIComponent(input.value)}&de=${german.checked}&limit=24`);
      if (!chips.childElementCount) {
        clear(chips, last.suggestions.map((s) => h('button', { type: 'button', class: 'filter-chip', onClick: () => search(s.query) }, s.label)));
      }
      drawResults();
    } catch (error) { clear(results, h('div', { class: 'callout warn' }, icon('alert', 16), h('span', {}, error.message))); }
  }
  function drawResults() {
    clear(results, last.items.length ? last.items.map((it) => h('button', { type: 'button', class: 'ft-hub-item', onClick: () => preview(it) },
      h('div', { class: 'ft-hub-item-top' }, h('strong', {}, it.id), it.gated ? h('span', { class: 'badge warn' }, icon('lock', 11), t('ft.gated')) : null),
      it.description ? h('p', {}, it.description) : null,
      h('small', {}, [t('ft.downloads', { downloads: num(it.downloads) }), it.likes ? `${num(it.likes)} ♥` : '', it.size ? t('ft.zeilen', { size: it.size }) : '',
        it.license ? t('ft.lizenz', { license: it.license }) : '', it.languages.length ? it.languages.join(', ') : ''].filter(Boolean).join(' · ')))) :
      h('div', { class: 'empty-search' }, icon('search', 20), german.checked ? t('ft.nichtsGefundenNurDeutsch') : t('ft.nichtsGefunden')));
    if (!last.token) {
      results.append(h('p', { class: 'field-help' }, t('ft.gesperrteDatensaetzeBrauchenEinen'),
        h('a', { href: '#/einstellungen?tab=schluessel', onClick: close }, t('ft.einstellungenSchluesselZugaenge')), '.'));
    }
  }
  async function drawTips() {
    if (!tipData) {
      try { tipData = await get('/finetune/hub/empfehlungen'); } catch { return; }
    }
    const groups = Object.entries(tipData.gruppen);
    clear(tips, h('details', { class: 'ft-hub-tipbox', open: true },
      h('summary', {}, icon('spark', 14), t('ft.empfohlenFuerWerkzeugeRecherche')),
      h('p', { class: 'field-help' }, t('ft.geprueftAufFormatUnd')),
      groups.map(([key, label]) => h('div', { class: 'ft-hub-tipgroup' }, h('h4', {}, label),
        h('div', { class: 'ft-hub-tiplist' }, tipData.items.filter((item) => item.gruppe === key).map((item) => h('button', {
          type: 'button', class: 'ft-hub-tip', title: item.was,
          onClick: () => preview({ id: item.id, license: item.lizenz, downloads: 0 }, item.config || '', '', { filter: item.filter || '', testfragen: key === 'testfragen', laenge: key === 'recherche' ? 8192 : 0 }),
        }, h('strong', {}, item.titel), h('small', {}, `${item.umfang} · ${item.lizenz}`), item.gesperrt ? h('span', { class: 'badge warn' }, icon('lock', 11), t('ft.schluessel')) : null)))))));
  }
  function listView() {
    clear(view,
      h('form', { class: 'ft-hub-search', onSubmit: (e) => { e.preventDefault(); search(); } }, input,
        h('label', { class: 'ft-hub-de' }, german, t('ft.nurDeutsch')), h('button', { class: 'btn primary', type: 'submit' }, icon('search', 15), t('ft.suchen'))),
      chips, tips, results);
    if (last) drawResults();
    drawTips();
  }

  // Vorschau mit Format, Beispielen (samt Werkzeug-Schritten) und den Einstellungen für die Übernahme
  async function preview(item, config = '', split = '', preset = {}, spalten = null, keep = null) {
    const opt = keep || { zuordnung: {}, nur_zugeordnet: false, filter: preset.filter || '', gedanken: false, max_tokens: preset.laenge || 0, als_testfragen: !!preset.testfragen };
    clear(view, h('div', { class: 'ft-hub-wait' }, h('span', { class: 'spinner' }), t('ft.wirdGeprueft', { id: item.id })));
    let info;
    try {
      info = await post('/finetune/hub/preview', { dataset: item.id, config, split, spalten, options: { ...opt, zuordnung: { '*': 'auto', ...opt.zuordnung } } });
    } catch (error) {
      clear(view, h('button', { class: 'linkish', type: 'button', onClick: listView }, t('ft.zurueckZurListe')),
        h('div', { class: 'callout warn' }, icon('alert', 16), h('span', {}, error.message)));
      return;
    }
    const again = (c = info.config, s = info.split, sp = spalten) => preview(item, c, s, preset, sp, opt);
    if (!opt.max_tokens) opt.max_tokens = info.flows ? 4096 : 2048;
    const splitSel = info.splits.length > 1 ? h('select', { onChange: (e) => { const [c, sp] = e.target.value.split('\u0001'); again(c, sp, null); } },
      info.splits.map((s) => h('option', { value: `${s.config}\u0001${s.split}`, selected: s.config === info.config && s.split === info.split }, s.config === 'default' ? s.split : s.config === 'datei' ? t('ft.datei2', { split: s.split }) : `${s.config} / ${s.split}`))) : null;
    const amounts = h('div', { class: 'segmented ft-hub-amounts' });
    const bigger = AMOUNTS.find((a) => info.total && a >= info.total);  // erste Stufe über der Zeilenzahl = „alle“
    const choices = AMOUNTS.filter((a) => !info.total || a < info.total).concat(bigger ? [bigger] : []);
    if (!choices.includes(state.amount)) state.amount = choices[Math.min(1, choices.length - 1)];
    const drawAmounts = () => clear(amounts, choices.map((a) => h('button', {
      type: 'button', class: state.amount === a ? 'active' : '', onClick: () => { state.amount = a; drawAmounts(); },
    }, info.total && a >= info.total ? t('ft.alle2', { total: num(info.total) }) : num(a))));
    drawAmounts();
    const lengths = h('div', { class: 'segmented' });
    const drawLengths = () => clear(lengths, LENGTHS.map(([v, label]) => h('button', { type: 'button', class: opt.max_tokens === v ? 'active' : '', onClick: () => { opt.max_tokens = v; drawLengths(); } }, label)));
    drawLengths();
    const name = h('input', { type: 'text', value: info.dataset.split('/').pop().replace(/[_-]+/g, ' ').slice(0, 80) });

    // Werkzeug-Zuordnung: fremder Name → Ægis-Werkzeug (Vorschlag vorausgewählt)
    const mapping = info.tool_names.length ? h('div', { class: 'ft-hub-map' },
      h('div', { class: 'field-label' }, icon('tool', 14), t('ft.werkzeugeZuordnenInDen', { tool_namesCount: info.tool_names.length })),
      h('p', { class: 'field-help' }, t('ft.zugeordneteAufrufeBekommenDen')),
      h('div', { class: 'ft-hub-maprows' }, info.tool_names.map((n) => {
        const current = n in opt.zuordnung ? opt.zuordnung[n] : (info.suggestion[n] || '');
        const sel = h('select', { 'aria-label': t('ft.zielFuer', { n }), onChange: (e) => { opt.zuordnung[n] = e.target.value; } },
          h('option', { value: '' }, t('ft.soLassen')),
          info.targets.map((item) => h('option', { value: item, selected: current === item }, TARGET_LABELS[item] || item)));
        return h('label', { class: 'ft-hub-maprow' }, h('code', {}, n), icon('chevron', 13), sel);
      })),
      h('label', { class: 'check-row' }, h('input', { type: 'checkbox', checked: opt.nur_zugeordnet, onChange: (e) => { opt.nur_zugeordnet = e.target.checked; } }),
        h('span', {}, t('ft.nurAblaeufeUebernehmenDeren')))) : null;
    const filterInput = h('input', { type: 'text', value: opt.filter, placeholder: t('ft.zBSearchCrawl'), onChange: (e) => { opt.filter = e.target.value; } });

    // Spalten von Hand zuordnen – wenn die Erkennung danebenliegt
    const handKind = h('select', {}, h('option', { value: '' }, t('ft.autoDetect')), Object.entries(info.kinds).map(([k, label]) => h('option', { value: k, selected: spalten?.art === k }, label)));
    const handFields = h('div', { class: 'ft-hub-handfields' });
    const handValues = { ...(spalten || {}) };
    const drawHand = () => clear(handFields, (KIND_FIELDS[handKind.value] || []).map(([key, label]) => h('label', { class: 'field' }, h('span', { class: 'field-label' }, label),
      h('select', { onChange: (e) => { handValues[key] = e.target.value; } }, h('option', { value: '' }, '—'), info.columns.map((c) => h('option', { value: c, selected: handValues[key] === c }, c))))));
    handKind.addEventListener('change', () => { handValues.art = handKind.value; drawHand(); });
    drawHand();
    const hand = h('details', { class: 'ft-hub-hand', open: !!spalten || !info.usable },
      h('summary', {}, icon('table', 14), t('ft.spaltenVonHandZuordnen')),
      h('div', { class: 'ft-hub-handrow' }, h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('ft.art')), handKind), handFields),
      h('button', { class: 'btn small', type: 'button', onClick: () => again(info.config, info.split, handKind.value ? { ...handValues, art: handKind.value } : null) }, icon('refresh', 13), t('ft.vorschauNeuLaden')));

    const go = h('button', { class: 'btn primary', type: 'button', disabled: !info.usable }, icon('download', 15), t('ft.uebernehmen'));
    go.addEventListener('click', async () => {
      go.disabled = true;
      try {
        const ds = await post('/finetune/hub/import', { dataset: info.dataset, config: info.config, split: info.split, limit: state.amount, dataset_id: datasetId, name: name.value, spalten, options: { ...opt, zuordnung: { '*': 'auto', ...Object.fromEntries(info.tool_names.map((n) => [n, n in opt.zuordnung ? opt.zuordnung[n] : (info.suggestion[n] || '')])) } } });
        toast(t('ft.gisUebernimmtZeilenAus', { min: num(Math.min(state.amount, info.total || state.amount)), dataset: info.dataset }));
        close();
        onStarted?.(ds);
      } catch (error) { toast(error.message, 'error'); go.disabled = false; }
    });
    const tip = info.empfehlung;
    clear(view,
      h('button', { class: 'linkish', type: 'button', onClick: listView }, t('ft.zurueckZurListe')),
      h('div', { class: 'ft-hub-head' },
        h('div', {}, h('strong', {}, info.dataset), h('small', {}, [info.total ? t('ft.zeilen2', { total: num(info.total) }) : info.from_file ? t('ft.direktAusDerDatei') : '', (tip?.lizenz || item.license) ? t('ft.lizenz2', { v1: tip?.lizenz || item.license }) : '', item.downloads ? t('ft.downloads', { downloads: num(item.downloads) }) : ''].filter(Boolean).join(' · '))),
        h('a', { class: 'btn small', href: `https://huggingface.co/datasets/${info.dataset}`, target: '_blank', rel: 'noopener noreferrer' }, icon('external', 13), t('ft.seite'))),
      tip ? h('p', { class: 'field-help ft-hub-tipnote' }, icon('spark', 13), tip.was) : null,
      h('div', { class: `ft-hub-format ${info.usable ? 'ok' : 'bad'}` }, icon(info.usable ? 'check' : 'alert', 15),
        h('span', {}, info.usable ? t('ft.erkannt', { label: info.format.label, v2: info.flows ? t('ft.vonBeispielenSindWerkzeug', { flows: info.flows, samplesCount: info.samples.length }) : '' }) : t('ft.passtNichtSpalten', { label: info.format.label, slice: info.columns.slice(0, 8).join(', ') }))),
      info.error ? h('div', { class: 'callout warn' }, icon('alert', 16), h('span', {}, info.error)) : null,
      splitSel ? h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('ft.teilDesDatensatzes')), splitSel) : null,
      info.samples.length ? h('div', { class: 'ft-hub-samples' }, info.samples.map((s) => h('div', { class: 'ft-hub-sample' },
        h('p', { class: 'q' }, s.prompt),
        s.schritte.length ? h('ol', { class: 'ft-hub-steps' }, s.schritte.map((line) => h('li', { class: line.startsWith('→') ? 'call' : line.startsWith('←') ? 'result' : '' }, line))) : null,
        h('p', { class: 'a' }, s.response)))) : null,
      hand,
      info.usable ? [
        mapping,
        h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('ft.nurAblaeufeMitDiesen')), filterInput,
          h('span', { class: 'field-help' }, t('ft.praktischBeiGrossenSammlungen'))),
        h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('ft.wieVieleZeilenLesen')), amounts,
          h('span', { class: 'field-help' }, t('ft.fuerStilUndTonfall'))),
        h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('ft.hoechstlaengeJeBeispielToken')), lengths,
          h('span', { class: 'field-help' }, t('ft.rechercheVerlaeufeSindLang'))),
        h('div', { class: 'ft-hub-checks' },
          h('label', { class: 'check-row' }, h('input', { type: 'checkbox', checked: opt.gedanken, onChange: (e) => { opt.gedanken = e.target.checked; } }), h('span', {}, t('ft.ueberlegungenThinkBehalten'))),
          h('label', { class: 'check-row' }, h('input', { type: 'checkbox', checked: opt.als_testfragen, onChange: (e) => { opt.als_testfragen = e.target.checked; } }), h('span', {}, t('ft.alsTestfragenUebernehmenZum')))),
        datasetId ? null : h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('ft.nameDesNeuenDatensatzes')), name),
        h('p', { class: 'field-help' }, t('ft.bitteDieLizenzBeachten')),
      ] : null,
      h('div', { class: 'modal-actions' }, h('button', { class: 'btn', type: 'button', onClick: close }, t('common.cancel')), go));
  }

  ({ close } = sheet({
    title: t('ft.oeffentlicheDatensaetze'), wide: true, sheetClass: 'ft-modal ft-hub',
    body: [h('p', { class: 'muted' }, t('ft.freiVerfuegbareDatensaetzeVon')),
      view],
  }));
  listView();
  search('function calling');
}

// --- Neuer Datensatz ------------------------------------------------------------------------------
async function newDataset(page, query) {
  const [meta, kbs, teacherData, options] = await Promise.all([get('/finetune/meta'), get('/kb'), get('/finetune/teachers'), get('/finetune/source-options')]);
  const teachers = teacherData.teachers;
  const state = { kind: meta.kinds[query.get('art')] ? query.get('art') : 'richtlinien', kbIds: new Set(), sensitive: true, contacts: new Set(), chats: new Set() };
  const form = h('form', { class: 'ft-form' });
  page.append(back('#/feintuning', t('ft.feintuning')), head(t('ft.neuerDatensatz'), t('ft.ausDiesenInhaltenEntstehen')), form);

  const name = h('input', { type: 'text', placeholder: t('ft.zBITSicherheitsrichtlinien'), required: true });
  const text = h('textarea', { rows: 9, placeholder: t('ft.richtlinienRegelnOderAnweisungen') });
  const style = h('input', { type: 'text', placeholder: t('ft.zBKnappFreundlich') });
  const teacher = h('select', {});
  const charName = h('input', { type: 'text', placeholder: t('ft.zBKapitaenKurz') });
  const charDesc = h('textarea', { rows: 3, placeholder: t('ft.werIstDerCharakter') });
  const charTraits = h('input', { type: 'text', placeholder: t('ft.traitsPlaceholder') });
  const charTone = h('input', { type: 'text', placeholder: t('ft.lockerDuztSeemaennischeSprueche') });
  const charTabus = h('input', { type: 'text', placeholder: t('ft.keineBeleidigungenKeineRechtsberatung') });
  const charExamples = h('textarea', { rows: 4, placeholder: t('ft.eigeneBeispieleJeZwei') });
  const warn = h('div', { class: 'callout warn ft-cloud', hidden: true }, icon('alert', 16), h('span', {}));
  const sensitive = h('input', { type: 'checkbox', checked: true });
  const kinds = h('div', { class: 'ft-kinds' });
  const sources = h('div', { class: 'ft-sources' });

  function drawTeachers() {
    const allowed = teachers.filter((item) => !state.sensitive || item.local);
    const current = teacher.value;
    clear(teacher, allowed.map((item) => h('option', { value: item.id }, item.label + (item.local ? '' : t('ft.cloud')))));
    const fallback = allowed.find((item) => item.id.startsWith('ollama:')) || allowed[0];
    teacher.value = allowed.some((item) => item.id === current) ? current : (state.sensitive ? fallback.id : (teachers.find((item) => !item.local) || fallback).id);
    drawWarn();
  }
  function drawWarn() {
    const item = teachers.find((x) => x.id === teacher.value);
    warn.hidden = !item || item.local;
    warn.querySelector('span').textContent = item && !item.local ? t('ft.zumErzeugenDerBeispiele', { v1: item.label.split(':')[0] }) : '';
  }
  teacher.addEventListener('change', drawWarn);
  sensitive.addEventListener('change', () => { state.sensitive = sensitive.checked; drawTeachers(); });

  function drawKinds() {
    clear(kinds, Object.entries(meta.kinds).map(([kind, k]) => h('button', {
      type: 'button', class: `ft-kind-btn ${state.kind === kind ? 'active' : ''}`, 'aria-pressed': String(state.kind === kind),
      onClick: () => { state.kind = kind; drawKinds(); drawSources(); },
    }, h('span', { class: `ft-kind ${kind}` }, icon(KIND_ICONS[kind], 18)), h('span', {}, h('strong', {}, k.label), h('small', {}, k.hint)))));
  }
  function drawSources() {
    if (state.kind === 'charakter') {
      clear(sources,
        h('div', { class: 'form-grid' }, field(t('ft.name'), charName), field(t('ft.eigenschaften'), charTraits, t('ft.mitKommaGetrennt'))),
        field(t('ft.beschreibung'), charDesc), h('div', { class: 'form-grid' }, field(t('ft.tonfall'), charTone), field(t('ft.tabus'), charTabus, t('ft.wasDerCharakterNie'))),
        field(t('ft.eigeneBeispieleOptional'), charExamples, t('ft.jeMehrGuteBeispiele')));
      return;
    }
    const pick = (items, set, label, sub, ic) => h('div', { class: 'ft-kb-list' }, items.map((it) => h('label', { class: `ft-kb ${set.has(it.id) ? 'on' : ''}` },
      h('input', { type: 'checkbox', checked: set.has(it.id), onChange: (e) => { if (e.target.checked) set.add(it.id); else set.delete(it.id); e.target.closest('label').classList.toggle('on', e.target.checked); } }),
      icon(ic, 16), h('span', {}, h('strong', {}, label(it)), h('small', {}, sub(it))))));
    const chatPicker = options.conversations.length ? h('details', { class: 'ft-more' }, h('summary', {}, icon('chat', 15), t('ft.eigeneGespraecheMitGis', { conversationsCount: options.conversations.length })),
      h('p', { class: 'field-help' }, t('ft.ihreFragenUndGis')),
      pick(options.conversations.slice(0, 24), state.chats, (c) => c.title, (c) => t('ft.antworten', { answers: num(c.answers), updated_at: relTime(c.updated_at) }), 'chat')) : null;
    if (state.kind === 'schreibstil') {
      clear(sources,
        h('div', { class: 'callout ft-private' }, icon('lock', 16), h('span', {}, t('ft.nurIhreEigenenAntworten'))),
        options.contacts.length ? h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('ft.kontakteLeerAlle')),
          pick(options.contacts, state.contacts, (c) => c.name, (c) => t('ft.eigeneNachrichten', { mine: num(c.mine) }), 'user'))
          : h('p', { class: 'field-help' }, t('ft.nochKeineWhatsAppChats')));
      return;
    }
    if (state.kind === 'frei') {
      clear(sources, h('p', { class: 'muted' }, t('ft.sieLegenDieBeispiele')), chatPicker);
      return;
    }
    clear(sources,
      h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('ft.wissensdatenbanken')),
        kbs.length ? h('div', { class: 'ft-kb-list' }, kbs.map((kb) => h('label', { class: `ft-kb ${state.kbIds.has(kb.id) ? 'on' : ''}` },
          h('input', {
            type: 'checkbox', checked: state.kbIds.has(kb.id),
            onChange: (e) => { if (e.target.checked) state.kbIds.add(kb.id); else state.kbIds.delete(kb.id); e.target.closest('label').classList.toggle('on', e.target.checked); },
          }),
          icon('book', 16), h('span', {}, h('strong', {}, kb.name), h('small', {}, t('ft.dokumente', { documents: num(kb.documents) })))))) : h('p', { class: 'field-help' }, t('ft.nochKeineWissensdatenbankAngelegt'))),
      field(t('ft.textEinfuegen'), text, t('ft.optionalZusaetzlichOderStatt')), chatPicker);
  }
  const field = (label, control, help) => h('label', { class: 'field' }, h('span', { class: 'field-label' }, label), control, help ? h('span', { class: 'field-help' }, help) : null);

  drawKinds();
  drawSources();
  drawTeachers();
  const submit = h('button', { class: 'btn primary', type: 'submit' }, icon('spark', 16), t('ft.anlegenUndBeispieleErzeugen'));
  form.append(
    h('section', { class: 'panel glass' }, h('h3', {}, t('ft.1Art')), kinds),
    h('section', { class: 'panel glass' }, h('h3', {}, t('ft.2NameUndInhalte')), field(t('ft.name'), name), sources),
    h('section', { class: 'panel glass' }, h('h3', {}, t('ft.3BeispieleErzeugen')),
      h('label', { class: 'field switch-field' }, h('div', {}, h('strong', {}, t('ft.sensibel2')), h('span', { class: 'field-help' }, t('ft.inhalteVerlassenDenRechner'))),
        h('span', { class: 'switch' }, sensitive, h('i'))),
      h('div', { class: 'form-grid' }, field(t('ft.lehrerModell'), teacher, t('ft.ohneKIMachtAus')), field(t('ft.stilDerAntworten'), style)),
      warn),
    h('div', { class: 'ft-form-actions' }, h('a', { class: 'btn', href: '#/feintuning' }, t('common.cancel')), submit));

  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    submit.disabled = true;
    const examples = [];
    const lines = charExamples.value.split('\n');
    for (let i = 0; i < lines.length; i += 1) {
      const q = lines[i].match(/^F:\s*(.+)/i);
      const a = lines[i + 1]?.match(/^A:\s*(.+)/i);
      if (q && a) { examples.push({ frage: q[1], antwort: a[1] }); i += 1; }
    }
    const body = {
      name: name.value, kind: state.kind, teacher: teacher.value, style: style.value, sensitive: state.sensitive,
      sources: { kb_ids: [...state.kbIds], text: text.value, contact_ids: [...state.contacts], conversation_ids: [...state.chats] },
      traits: state.kind === 'charakter' ? { name: charName.value, beschreibung: charDesc.value, eigenschaften: charTraits.value, tonfall: charTone.value, tabus: charTabus.value, beispiele: examples } : null,
    };
    try {
      const dataset = await post('/finetune/datasets', body);
      if (state.kind !== 'frei') await post(`/finetune/datasets/${dataset.id}/generate`, {});
      else if (state.chats.size) await post(`/finetune/datasets/${dataset.id}/sources`, { conversation_ids: [...state.chats] });
      navigate(`#/feintuning/daten/${dataset.id}`);
    } catch (error) {
      toast(error.message, 'error');
      submit.disabled = false;
    }
  });
}

// --- Datensatz prüfen -----------------------------------------------------------------------------
async function datasetView(page, id, poll) {
  let ds = await get(`/finetune/datasets/${id}`);
  const state = { q: '', filter: '', ids: null, items: [], total: 0, quality: null };
  const top = h('div');
  const qualityBox = h('div');
  const list = h('div', { class: 'ft-examples' });
  const search = h('input', { type: 'search', placeholder: t('ft.beispieleDurchsuchen'), class: 'ft-search' });
  const chips = h('div', { class: 'ft-chips', role: 'tablist' });
  const bulkBar = h('div', { class: 'ft-bulk' });
  const fileInput = h('input', { type: 'file', accept: '.csv,.tsv,.jsonl,.json,.md,.txt,.parquet,.gz', hidden: true });
  page.append(back('#/feintuning', t('ft.feintuning')), top, qualityBox,
    h('section', { class: 'ft-section' },
      h('div', { class: 'ft-list-head' }, h('h2', { class: 'section-title' }, icon('table', 18), t('ft.beispiele')), search,
        h('button', { class: 'btn small', type: 'button', onClick: () => addExample() }, icon('plus', 14), t('ft.beispiel'))),
      chips, bulkBar, list), fileInput);

  fileInput.addEventListener('change', async () => {
    const file = fileInput.files[0];
    if (!file) return;
    try {
      const binary = /\.(parquet|gz)$/i.test(file.name);
      let r;
      if (binary) {
        const form = new FormData();
        form.append('file', file);
        r = await api(`/finetune/datasets/${ds.id}/import-file`, { method: 'POST', form });
      } else {
        r = await post(`/finetune/datasets/${ds.id}/import`, { text: await file.text(), filename: file.name });
      }
      toast(t('ft.beispieleAusUebernommen', { added: num(r.added), name: file.name }));
      await refreshAll();
    } catch (error) { toast(error.message, 'error'); }
    fileInput.value = '';
  });

  function drawTop() {
    const p = ds.progress || {};
    const pct = p.total ? (100 * p.done) / p.total : 0;
    clear(top,
      head(ds.name, t('ft.angelegt', { kind_label: ds.kind_label, v2: ds.sensitive ? t('ft.sensibelNurLokal') : '', created_at: relTime(ds.created_at) }),
        h('a', { class: 'btn', href: `#/feintuning/daten/${ds.id}/versionen`, title: t('versions.open') }, icon('clock', 15), t('versions.title')),
        h('a', { class: 'btn', href: `/api/finetune/datasets/${ds.id}/export`, download: '' }, icon('download', 15), 'JSONL'),
        ds.images ? h('a', { class: 'btn', href: `/api/finetune/datasets/${ds.id}/export?bilder=1`, download: '', title: t('ft.mitDenBildernSelbst') }, icon('image', 15), t('ft.jsonlMitBildern')) : null,
        ds.sources?.vorlage?.seeds ? h('button', { class: 'btn', type: 'button', onClick: () => growDialog() }, icon('refresh', 15), t('ft.mehrErzeugen')) : null,
        ds.kind !== 'frei' ? h('button', {
          class: 'btn', type: 'button', disabled: ds.generating,
          onClick: async () => { try { ds = await post(`/finetune/datasets/${ds.id}/generate`, {}); drawTop(); } catch (error) { toast(error.message, 'error'); } },
        }, icon('refresh', 15), t('ft.mehrErzeugen')) : null,
        h('a', { class: `btn ${ds.approved < 10 ? 'disabled' : ''}`, href: `#/feintuning/autopilot/neu?daten=${ds.id}`, title: t('ft.gisTrainiertVonSelbst') }, icon('spark', 15), t('ft.autopilot')),
        h('a', { class: `btn primary ${ds.approved < 10 ? 'disabled' : ''}`, href: `#/feintuning/training/neu?daten=${ds.id}` }, icon('play', 15), t('ft.trainingStarten'))),
      ds.generating && p.phase === 'lehrer' ? teacherProgress(ds, (d) => { ds = d; refreshAll(); }) : ds.generating ? h('div', { class: 'ft-gen glass' }, h('span', { class: 'spinner' }),
        h('div', {}, h('strong', {}, p.phase === 'web' ? t('ft.webseitenWerdenGelesenGelesen', { v1: num(p.pages || 0), v2: p.skipped ? t('ft.uebersprungen', { skipped: num(p.skipped) }) : '' })
          : p.phase === 'hub' ? t('ft.huggingFaceWirdUebernommen', { v1: num(p.examples || 0) }) : t('ft.beispieleWerdenErzeugtBisher', { v1: num(p.examples || 0) })),
          h('small', {}, p.phase === 'web' ? (p.current ? t('ft.lastPage', { page: p.current }) : t('ft.prueftRobotsTxt'))
            : p.phase === 'hub' ? t('ft.vonZeilenGelesen', { v1: num(p.done || 0), v2: num(p.total || 0) }) : t('ft.abschnittVon', { v1: p.done || 0, v2: p.total || '?' })),
          h('div', { class: 'ft-progress' }, h('i', { style: { width: `${pct}%` } })))) : null,
      ds.status === 'fehler' ? h('div', { class: 'callout warn' }, icon('alert', 16), h('span', {}, ds.error)) : null,
      h('div', { class: 'ft-kpis' },
        kpi(t('ft.beispiele'), num(ds.examples)), kpi(t('ft.freigegeben'), num(ds.approved), ds.approved < 10 ? t('ft.mind10Besser50') : ds.approved < 50 ? t('ft.gutMehrWirdBesser') : t('ft.veryGood')),
        kpi(t('ft.testfragen'), num(ds.tests || 0), ds.tests >= 3 ? t('ft.bewertenDasErgebnis') : t('ft.empfohlen510')),
        ds.clicks ? kpi(t('fttech.klickKpi'), num(ds.clicks), t('fttech.klickKpiHint')) : null,
        ds.flows ? kpi(t('ft.werkzeugAblaeufe2'), num(ds.flows), ds.images ? t('ft.mitBild3', { images: num(ds.images) }) : '') : null,
        kpi(t('ft.laenge'), t('ft.tokens2', { avg_tokens: num(ds.stats.avg_tokens) })), kpi(t('ft.gesamt'), t('ft.tokens', { tokens: num(ds.stats.tokens) }))),
      h('div', { class: 'ft-toolbar glass' },
        tool('upload', t('ft.importieren'), t('ft.csvJSONLJSONOder'), () => fileInput.click()),
        tool('download', t('ft.oeffentlicheDatensaetze'), t('ft.huggingFaceDurchsuchen'), () => hubDialog({ datasetId: ds.id, onStarted: (d) => { ds = d; drawTop(); } })),
        tool('globe', t('ft.ausDemWeb'), t('ft.webseitenUndFAQsAuslesen'), () => webDialog()),
        tool('chat', t('ft.ausChatsWhatsApp'), t('ft.eigeneGespraecheEigenerStil'), () => sourcesDialog()),
        tool('spark', t('ft.erweitern'), t('ft.umformulierungenUndAbgrenzung'), () => augmentDialog()),
        tool('book', t('teacher.tool'), t('teacher.toolHint'), () => teacherDialog(ds, (d) => { ds = d; drawTop(); }).catch((error) => toast(error.message, 'error'))),
        tool('star', t('ft.testfragenWaehlen'), t('ft.beiseitelegenZumBewerten'), () => pickTests()),
        tool('check', t('ft.fuersTrainingAufbereiten'), t('ft.saeubernKuerzenDoppeltesRaus'), () => prepareDataset())),
      teacherPanel(ds), webPanel(), hubPanel(), systemPanel());
  }
  function hubPanel() {
    const hf = ds.sources?.huggingface;
    if (!hf || ds.generating || !hf.added) return null;
    const next = (hf.offset || 0) + (hf.rows || 0);
    const more = h('button', { class: 'btn small', type: 'button' }, icon('plus', 13), t('ft.weitereHolen', { v1: num(hf.limit || 500) }));
    more.addEventListener('click', async () => {
      more.disabled = true;
      try {
        ds = await post('/finetune/hub/import', { dataset: hf.dataset, config: hf.config, split: hf.split, limit: hf.limit || 500, offset: next, dataset_id: ds.id, spalten: hf.spalten || null, options: hf.options || null });
        drawTop();
      } catch (error) { toast(error.message, 'error'); more.disabled = false; }
    });
    return h('div', { class: 'panel glass ft-hub-src' }, icon('download', 15),
      h('span', {}, t('ft.ausHuggingFace'), h('a', { href: `https://huggingface.co/datasets/${hf.dataset}`, target: '_blank', rel: 'noopener noreferrer' }, hf.dataset),
        h('small', {}, t('ft.beispieleAusZeile', { added: num(hf.added), v2: num((hf.offset || 0) + 1), next: num(next), v4: hf.flows ? t('ft.werkzeugAblaeufe3', { flows: num(hf.flows) }) : '', v5: hf.shortened ? t('ft.gekuerzt', { shortened: num(hf.shortened) }) : '', v6: hf.skipped ? t('ft.uebersprungen2', { skipped: num(hf.skipped) }) : '' }))), more);
  }
  function webPanel() {
    const w = ds.sources?.web;
    if (!w || ds.generating || (!w.pages?.length && !w.skipped?.length)) return null;
    return h('details', { class: 'panel glass ft-web' },
      h('summary', {}, icon('globe', 15), t('ft.ausDemWebSeiten', { pagesCount: num(w.pages.length) }), w.skipped?.length ? h('span', { class: 'muted' }, t('ft.uebersprungen3', { skippedCount: num(w.skipped.length) })) : null),
      h('ul', { class: 'ft-web-list' },
        w.pages.map((pg) => h('li', {}, icon('check', 13), h('a', { href: pg.url, target: '_blank', rel: 'noopener noreferrer' }, pg.title || pg.url), h('small', {}, t('ft.zeichen', { chars: num(pg.chars), v2: pg.faq ? t('ft.fragenErkannt', { faq: pg.faq }) : '' })))),
        (w.skipped || []).map((sk) => h('li', { class: 'skipped' }, icon('x', 13), h('span', {}, sk.url), h('small', {}, sk.reason)))));
  }
  const kpi = (label, value, trend) => h('div', { class: 'kpi' }, h('span', { class: 'kpi-label' }, label), h('span', { class: 'kpi-value' }, value), trend ? h('span', { class: 'trend' }, trend) : null);
  const tool = (ic, label, sub, onClick) => h('button', { class: 'ft-tool', type: 'button', onClick }, h('span', { class: 'ft-tool-icon' }, icon(ic, 17)), h('span', {}, h('strong', {}, label), h('small', {}, sub)));

  function systemPanel() {
    const area = h('textarea', { rows: 3 }, ds.system_prompt);
    const save = h('button', {
      class: 'btn small', type: 'button',
      onClick: async () => { ds = await patch(`/finetune/datasets/${ds.id}`, { system_prompt: area.value }); toast(t('ft.gespeichert')); },
    }, t('common.save'));
    return h('details', { class: 'panel glass ft-system' }, h('summary', {}, icon('notes', 16), t('ft.systemAnweisung'), h('small', {}, t('ft.stehtImFertigenModell'))),
      area, h('div', {}, save));
  }

  function drawQuality() {
    const qr = state.quality;
    if (!qr || !qr.count) { clear(qualityBox); return; }
    const checks = new Map();
    const rows = qr.issues.map((issue) => {
      const box = h('input', { type: 'checkbox', checked: (qr.fix_default || []).includes(issue.kind) });
      checks.set(issue.kind, box);
      return h('div', { class: `ft-issue ${issue.kind === 'geheimnis' ? 'bad' : ''}` }, h('label', {}, box),
        h('button', { class: 'linkish', type: 'button', onClick: () => { state.ids = issue.ids; state.filter = ''; drawChips(); loadExamples(); } }, issue.label),
        h('b', {}, num(issue.count)));
    });
    clear(qualityBox, h('section', { class: 'ft-quality glass' },
      h('div', { class: `ft-q-score ${scoreClass(qr.score)}` }, h('strong', {}, qr.score), h('span', {}, t('ft.qualitaet'))),
      h('div', { class: 'ft-q-main' },
        h('h3', {}, qr.issues.length ? t('ft.gefunden') : t('ft.keineAuffaelligkeiten'), h('small', {}, t('ft.freigegebeneBeispieleGeprueft', { count: num(qr.count) }))),
        rows.length ? h('div', { class: 'ft-issues' }, rows) : null,
        qr.tips.length ? h('ul', { class: 'ft-tips' }, qr.tips.map((item) => h('li', {}, item))) : null,
        h('div', { class: 'ft-origins' }, Object.entries(qr.origins).map(([k, v]) => h('span', { class: 'pill' }, `${ORIGINS[k] || k} ${num(v)}`)))),
      rows.length ? h('button', {
        class: 'btn small', type: 'button',
        onClick: async () => {
          const kinds = [...checks].filter(([, b]) => b.checked).map(([k]) => k);
          if (!kinds.length) return;
          try { const r = await post(`/finetune/datasets/${ds.id}/quality/fix`, { kinds }); state.quality = { ...r.quality, origins: qr.origins }; toast(t('ft.bereinigtDoppelteGeloeschtAnderes')); await refreshAll(); } catch (error) { toast(error.message, 'error'); }
        },
      }, icon('check', 14), t('ft.bereinigen')) : null));
  }

  function drawChips() {
    clear(chips, FILTERS.map(([key, label]) => h('button', {
      type: 'button', class: `filter-chip ${state.filter === key && !state.ids ? 'on' : ''}`,
      onClick: () => { state.filter = key; state.ids = null; drawChips(); loadExamples(); },
    }, label)), state.ids ? h('button', { type: 'button', class: 'filter-chip on', onClick: () => { state.ids = null; drawChips(); loadExamples(); } }, t('ft.auswahl', { idsCount: state.ids.length })) : null);
  }

  function drawBulk() {
    const ids = state.items.map((e) => e.id);
    if (!ids.length || (!state.filter && !state.ids && !state.q)) { clear(bulkBar); return; }
    const act = (action, label, ic, danger) => h('button', {
      class: `btn small ${danger ? 'danger' : ''}`, type: 'button',
      onClick: async () => {
        if (action === 'loeschen' && !await confirmDialog(t('ft.beispieleLoeschen', { idsCount: ids.length }), t('ft.dasLaesstSichNicht'), t('common.delete'))) return;
        await post(`/finetune/datasets/${ds.id}/bulk`, { ids, action }); toast(t('ft.beispiele2', { idsCount: ids.length, label })); await refreshAll();
      },
    }, icon(ic, 13), label);
    clear(bulkBar, h('span', {}, t('ft.fuerAlleAngezeigten', { idsCount: num(ids.length) })), act('freigeben', 'freigeben', 'check'), act('sperren', 'sperren', 'x'),
      act('test', t('ft.alsTestfrage'), 'star'), act('training', t('ft.insTraining'), 'play'), act('loeschen', t('ft.loeschen'), 'trash', true));
  }

  function exampleRow(ex) {
    const toggle = h('input', {
      type: 'checkbox', checked: ex.approved, title: t('ft.insTrainingUebernehmen'),
      onChange: async (e) => { await patch(`/finetune/examples/${ex.id}`, { approved: e.target.checked }); row.classList.toggle('off', !e.target.checked); refreshStats(); },
    });
    const issues = state.quality?.details?.[String(ex.id)] || [];
    const isTest = ex.split === 'test';
    const row = h('article', { class: `ft-example ${ex.approved ? '' : 'off'} ${isTest ? 'test' : ''}` },
      h('label', { class: 'ft-approve' }, toggle),
      h('div', { class: 'ft-qa' },
        h('p', { class: 'ft-q' }, h('b', {}, 'F'), ex.image ? splitAttachment(ex.prompt)[0] || t('ft.nurDasBild') : longText(ex.prompt)),
        ex.image ? imageBox(ex) : null,
        ex.flow && !ex.klick ? flowSteps(ex.flow) : null,
        h('p', { class: 'ft-a' }, h('b', {}, 'A'), longText(ex.response)),
        h('small', {}, isTest ? h('span', { class: 'ft-test-tag' }, icon('star', 11), t('ft.testfrage')) : null,
          [ORIGINS[ex.origin] || ex.origin, ex.source].filter(Boolean).join(' · '),
          issues.map((item) => h('span', { class: 'ft-issue-tag' }, icon('alert', 11), item)))),
      h('div', { class: 'ft-ex-actions' },
        h('button', {
          class: `icon-btn ${isTest ? 'active' : ''}`, type: 'button', title: isTest ? t('ft.zurueckInsTraining') : t('ft.alsTestfrageBeiseitelegen'),
          onClick: async () => { const saved = await patch(`/finetune/examples/${ex.id}`, { split: isTest ? '' : 'test' }); row.replaceWith(exampleRow(saved)); refreshStats(); },
        }, icon('star', 15)),
        h('button', { class: 'icon-btn', type: 'button', title: t('ft.bearbeiten'), onClick: () => editExample(ex, row) }, icon('edit', 15)),
        h('button', {
          class: 'icon-btn', type: 'button', title: t('common.delete'),
          onClick: async () => { await del(`/finetune/examples/${ex.id}`); row.remove(); refreshStats(); },
        }, icon('trash', 15))));
    return row;
  }

  // Ganze Dokumente als Beispiel (T20): Anfang und Ende – dort steht die eigentliche Frage –, der Rest auf Knopfdruck
  function longText(text) {
    if (text.length <= 1200) return text;
    let open = false;
    const body = h('span');
    const button = h('button', { class: 'btn small', type: 'button', onClick: () => { open = !open; draw(); } });
    const draw = () => {
      body.textContent = open ? text : `${text.slice(0, 360).trimEnd()} …\n\n… ${text.slice(-240).trimStart()}`;
      button.textContent = open ? t('fttech.textLess') : t('fttech.textMore', { n: num(text.length) });
      button.setAttribute('aria-expanded', String(open));
    };
    draw();
    return h('span', { class: 'ft-long' }, body, button);
  }

  // Image examples: the question holds what Ægis reads from the image in the chat (text recognition or metadata)
  function splitAttachment(prompt) {
    const at = prompt.indexOf(ATTACHED);
    return at < 0 ? [prompt, ''] : [prompt.slice(0, at).trim(), prompt.slice(at).replace(ATTACHED_HEAD, '')];
  }

  function imageBox(ex) {
    if (ex.klick) return h('div', { class: 'ft-klick-example' }, clickScreen(ex.image.url, { ...ex.klick, ziel: ex.klick.name }, ex.prompt));
    const src = `${ex.image.url}?v=${encodeURIComponent((ex.image.text || []).join('|').length)}-${ex.image.eigenes_foto ? 1 : 0}`;
    const read = splitAttachment(ex.prompt)[1];
    return h('figure', { class: 'ft-ex-image' },
      h('a', { href: src, target: '_blank', rel: 'noopener', title: t('ft.bildGrossOeffnen') }, h('img', { src, alt: t('ft.bild', { datei: ex.image.datei }), loading: 'lazy' })),
      h('figcaption', {}, h('span', { class: 'ft-ex-image-tag' }, icon('image', 11), ex.image.eigenes_foto ? t('ft.eigenesFoto') : ART_LABELS[ex.image.art] || t('ft.bild2'), ' · ', ex.image.datei),
        read ? h('span', { class: 'ft-ex-image-read' }, read) : null));
  }

  // Werkzeug-Ablauf: Aufrufe mit Angaben, Ergebnisse und Rückfragen zwischen Frage und Antwort
  function flowSteps(steps) {
    return h('ol', { class: 'ft-flow' }, steps.map((st) => h('li', { class: `ft-flow-${st.kind}` },
      st.kind === 'call' ? [icon('tool', 12), h('code', {}, st.name), h('span', {}, st.text ? `(${st.text})` : '()')]
        : st.kind === 'result' ? [icon('chevron', 12), h('span', {}, st.text)]
          : st.kind === 'vorgegeben' ? [icon('monitor', 12), h('span', {}, h('em', {}, t('ft.vonGisEingefuegtWird')), st.text)]
            : [h('b', {}, st.kind === 'user' ? 'F' : 'A'), h('span', {}, st.text)])));
  }

  function editExample(ex, row) {
    const [head] = ex.image ? splitAttachment(ex.prompt) : [ex.prompt];
    const q = h('textarea', { rows: 2, 'aria-label': t('ft.frage') }, head);
    const a = h('textarea', { rows: 4, 'aria-label': t('ft.antwort') }, ex.response);
    const screen = ex.image && ['mac', 'windows'].includes(ex.image.art) && !ex.image.eigenes_foto; // gezeichneter Bildschirm
    const imageText = ex.image ? h('textarea', { rows: Math.min(8, Math.max(3, (ex.image.text || []).length + 1)), 'aria-label': screen ? t('ft.beschriftungenDerBedienelemente') : t('ft.textImBild') }, (ex.image.text || []).join('\n')) : null;
    const photo = h('input', { type: 'file', accept: 'image/*', hidden: true });
    const stepsBox = ex.steps ? h('ol', { class: 'ft-step-edit' }) : null;
    const editors = [];
    if (ex.steps) {
      ex.steps.forEach((st, i) => {
        const json = (v) => JSON.stringify(v ?? {}, null, 2);
        let ed;
        if (st.role === 'assistant' && st.calls?.length) {
          const call = st.calls[0];
          ed = { kind: 'call', name: h('input', { type: 'text', value: call.name, 'aria-label': t('ft.schrittWerkzeug', { v1: i + 1 }) }),
            text: h('input', { type: 'text', value: st.content || '', placeholder: t('ft.textVorDemAufruf'), 'aria-label': t('ft.schrittText', { v1: i + 1 }) }),
            args: h('textarea', { rows: Math.min(10, json(call.arguments).split('\n').length), class: 'mono', 'aria-label': t('ft.schrittAngabenJSON', { v1: i + 1 }) }, json(call.arguments)) };
          stepsBox.append(h('li', { class: 'ft-step call' }, h('span', { class: 'ft-step-label' }, icon('tool', 12), t('ft.aufruf')), ed.name, ed.args, ed.text));
        } else if (st.role === 'tool') {
          const value = typeof st.content === 'string' ? st.content : json(st.content);
          ed = { kind: 'result', name: st.name, content: h('textarea', { rows: Math.min(10, value.split('\n').length), class: 'mono', 'aria-label': t('ft.schrittErgebnisVon', { v1: i + 1, name: st.name }) }, value) };
          stepsBox.append(h('li', { class: 'ft-step result' }, h('span', { class: 'ft-step-label' }, icon('chevron', 12), t('ft.ergebnisVon', { name: st.name })), ed.content));
        } else {
          ed = { kind: st.role, flags: { vorgegeben: !!st.vorgegeben, bild: !!st.bild }, content: h('textarea', { rows: st.vorgegeben ? 6 : 2, 'aria-label': t('ft.schritt2', { v1: i + 1 }) }, st.content || '') };
          stepsBox.append(h('li', { class: `ft-step ${st.role}` }, h('span', { class: 'ft-step-label' }, st.vorgegeben ? t('ft.vonGisEingefuegtErgebnis') : st.role === 'user' ? t('ft.nutzer') : t('ft.modellZwischenantwort')), ed.content));
        }
        editors.push(ed);
      });
    }
    const readSteps = () => editors.map((ed, i) => {
      const parse = (text, what) => { try { return JSON.parse(text || '{}'); } catch { throw new Error(t('ft.schrittIstKeinGueltiges', { v1: i + 1, what })); } };
      if (ed.kind === 'call') return { role: 'assistant', content: ed.text.value, calls: [{ name: ed.name.value.trim(), arguments: parse(ed.args.value, t('ft.dieAngaben')) }] };
      if (ed.kind === 'result') { const item = ed.content.value.trim(); let c = item; if (/^[{[]/.test(item)) c = parse(item, t('ft.dasErgebnis')); return { role: 'tool', name: ed.name, content: c }; }
      const out = { role: ed.kind, content: ed.content.value };
      if (ed.flags?.vorgegeben) out.vorgegeben = true;
      if (ed.flags?.bild) out.bild = true;
      return out;
    });
    photo.addEventListener('change', async () => {
      const file = photo.files[0];
      if (!file) return;
      const form = new FormData();
      form.append('file', file);
      try {
        const saved = await api(`/finetune/examples/${ex.id}/image`, { method: 'POST', form });
        Object.assign(ex, saved);
        toast(t('ft.eigenesFotoUebernommenDen'));
        const img = formEl.querySelector('.ft-ex-image img');
        if (img) img.src = `${saved.image.url}?v=${Date.now()}`;
      } catch (error) { toast(error.message, 'error'); }
      photo.value = '';
    });
    const formEl = h('form', { class: 'ft-example editing' }, h('div', { class: 'ft-qa' },
      h('span', { class: 'ft-edit-label' }, t('ft.frage')), q,
      ex.image ? h('div', { class: 'ft-edit-image' }, imageBox(ex),
        h('div', { class: 'ft-edit-image-side' },
          screen
            ? h('span', { class: 'ft-edit-label' }, t('ft.beschriftungen'), h('small', {}, t('ft.eineZeileJeBedienelement')))
            : h('span', { class: 'ft-edit-label' }, t('ft.textImBild'), h('small', {}, t('ft.eineZeileJeZeile'))), imageText,
          screen ? null : h('button', { class: 'btn small', type: 'button', onClick: () => photo.click() }, icon('upload', 14), t('ft.eigenesFotoStattDer')), screen ? null : photo)) : null,
      ex.steps ? [h('span', { class: 'ft-edit-label' }, t('ft.werkzeugSchritte'), h('small', {}, t('ft.angabenUndErgebnisseAls'))), ex.steps.length ? stepsBox : h('p', { class: 'muted' }, t('ft.keineAufrufeDasModell'))] : null,
      h('span', { class: 'ft-edit-label' }, t('ft.antwort')), a,
      h('div', { class: 'ft-edit-actions' }, h('button', { class: 'btn small', type: 'button', onClick: () => formEl.replaceWith(ex.image ? exampleRow(ex) : row) }, t('common.cancel')),
        h('button', { class: 'btn primary small', type: 'submit' }, t('common.save')))));
    formEl.addEventListener('submit', async (event) => {
      event.preventDefault();
      try {
        const attached = ex.image && ex.prompt.includes(ATTACHED); // a screen in a tool sequence is not attached to the question
        const body = { prompt: attached ? t('ft.angehaengteDatei', { value: q.value.trim(), datei: ex.image.datei, v3: splitAttachment(ex.prompt)[1] }) : q.value, response: a.value };
        if (ex.steps) body.steps = readSteps();
        if (imageText) body.image_text = imageText.value.split('\n');
        const saved = await patch(`/finetune/examples/${ex.id}`, body);
        formEl.replaceWith(exampleRow(saved));
      } catch (error) { toast(error.message, 'error'); }
    });
    row.replaceWith(formEl);
    q.focus();
  }

  function growDialog() {
    const count = h('select', { 'aria-label': t('ft.wieViele') }, [200, 500, 1000, 2000, 5000].map((n) => h('option', { value: n, selected: n === 500 }, t('ft.beispiele3', { n: num(n) }))));
    modal(t('ft.mehrBeispieleErzeugen'), [
      h('p', { class: 'muted' }, t('ft.gisBautEineNeue')),
      h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('ft.wieViele')), count),
    ], t('ft.erzeugen'), async () => {
      const r = await post(`/finetune/datasets/${ds.id}/mehr`, { count: Number(count.value) });
      toast(t('ft.neueBeispieleHinzugefuegt', { added: num(r.added) }));
      await refreshAll();
    });
  }

  function addExample() {
    const q = h('textarea', { rows: 2, placeholder: t('ft.frageWieSieJemand') });
    const a = h('textarea', { rows: 4, placeholder: t('ft.dieAntwortDieDas') });
    const form = h('form', { class: 'ft-example editing new' }, h('div', { class: 'ft-qa' }, q, a,
      h('div', { class: 'ft-edit-actions' }, h('button', { class: 'btn small', type: 'button', onClick: () => form.remove() }, t('common.cancel')),
        h('button', { class: 'btn primary small', type: 'submit' }, t('ft.hinzufuegen')))));
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      try { await post(`/finetune/datasets/${ds.id}/examples`, { items: [{ prompt: q.value, response: a.value }] }); await refreshAll(); } catch (error) { toast(error.message, 'error'); }
    });
    list.prepend(form);
    q.focus();
  }


  function augmentDialog() {
    const para = h('input', { type: 'range', min: 0, max: 5, value: 2 });
    const paraOut = h('b', {}, '2');
    para.addEventListener('input', () => { paraOut.textContent = para.value; });
    const refuse = h('input', { type: 'number', min: 0, max: 30, value: 8 });
    const contact = h('input', { type: 'text', placeholder: t('ft.zBDieIT') });
    const teacher = ds.teacher && ds.teacher !== 'ohne' && (!ds.sensitive || ds.teacher.startsWith('ollama:')) ? ds.teacher : '';
    modal(t('ft.datensatzErweitern'), [
      h('p', { class: 'muted' }, teacher ? t('ft.dasLehrerModellFormuliert', { teacher }) : t('ft.ohneKIFesteUmformulierungen')),
      h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('ft.umformulierungenJeFrage'), paraOut), para,
        h('span', { class: 'field-help' }, t('ft.gleicheAntwortAndereFrage'))),
      h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('ft.abgrenzungsBeispiele')), refuse,
        h('span', { class: 'field-help' }, t('ft.fragenAusserhalbIhrerUnterlagen'))),
      h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('ft.verweisAuf')), contact),
    ], t('ft.erweitern'), async () => {
      const r = await post(`/finetune/datasets/${ds.id}/augment`, { paraphrases: Number(para.value), refusals: Number(refuse.value), contact: contact.value });
      toast(t('ft.neueBeispieleUmformulierungenAbgrenzungen', { added: num(r.added), paraphrased: num(r.paraphrased), refusals: num(r.refusals) }));
      await refreshAll();
    });
  }

  function webDialog() {
    const urls = h('textarea', { rows: 4, placeholder: t('ft.urlsPlaceholder') });
    let mode = 'seiten';
    const pages = h('input', { type: 'number', min: 1, max: 200, value: 20 });
    const pagesField = h('label', { class: 'field', hidden: true }, h('span', { class: 'field-label' }, t('ft.hoechstensSeiten')), pages);
    const modes = h('div', { class: 'segmented' });
    const drawModes = () => clear(modes, [['seiten', t('ft.nurDieseSeiten')], ['bereich', t('ft.ganzerBereichDerWebsite')]].map(([id, label]) => h('button', {
      type: 'button', class: mode === id ? 'active' : '', onClick: () => { mode = id; pagesField.hidden = id !== 'bereich'; drawModes(); },
    }, label)));
    drawModes();
    const faq = h('input', { type: 'checkbox', checked: true });
    const texts = h('input', { type: 'checkbox', checked: true });
    modal(t('ft.ausDemWeb'), [
      h('p', { class: 'muted' }, t('ft.gisLiestOeffentlicheSeiten')),
      h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('ft.webadressenEineJeZeile')), urls),
      h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('ft.umfang')), modes,
        h('span', { class: 'field-help' }, t('ft.ganzerBereichAuchVerlinkte'))),
      pagesField,
      h('label', { class: 'ft-check' }, faq, h('span', {}, h('strong', {}, t('ft.fragenUndAntwortenUebernehmen')), h('small', {}, t('ft.faqBereicheAufklappbareFragen')))),
      h('label', { class: 'ft-check' }, texts, h('span', {}, h('strong', {}, t('ft.ausDemUebrigenText')), h('small', {}, ds.teacher && ds.teacher !== 'ohne' && (!ds.sensitive || ds.teacher.startsWith('ollama:')) ? t('ft.withTeacher', { teacher: ds.teacher }) : t('ft.ohneKIAusRegeln')))),
      h('p', { class: 'field-help' }, t('ft.bitteNurInhalteVerwenden')),
    ], t('ft.lesenStarten'), async () => {
      ds = await post(`/finetune/datasets/${ds.id}/web`, { urls: urls.value, mode, max_pages: Number(pages.value), faq: faq.checked, texts: texts.checked });
      toast(t('ft.gisLiestDieSeiten'));
      drawTop();
    });
  }

  async function sourcesDialog() {
    const options = await get('/finetune/source-options');
    const chats = new Set();
    const contacts = new Set();
    const pick = (items, set, label, sub, ic) => items.length ? h('div', { class: 'ft-kb-list compact' }, items.map((it) => h('label', { class: 'ft-kb' },
      h('input', { type: 'checkbox', onChange: (e) => { if (e.target.checked) set.add(it.id); else set.delete(it.id); e.target.closest('label').classList.toggle('on', e.target.checked); } }),
      icon(ic, 15), h('span', {}, h('strong', {}, label(it)), h('small', {}, sub(it)))))) : h('p', { class: 'field-help' }, t('ft.keineVorhanden'));
    modal(t('ft.ausEigenenNachrichten'), [
      h('h3', {}, t('ft.gespraecheMitGis')), pick(options.conversations.slice(0, 30), chats, (c) => c.title, (c) => t('ft.antworten2', { answers: num(c.answers) }), 'chat'),
      h('h3', {}, t('ft.meinWhatsAppSchreibstil')), h('p', { class: 'field-help' }, t('ft.nachrichtDesGegenuebersIhre')),
      pick(options.contacts, contacts, (c) => c.name, (c) => t('ft.eigeneNachrichten', { mine: num(c.mine) }), 'user'),
    ], t('ft.uebernehmen'), async () => {
      if (!chats.size && !contacts.size) { toast(t('ft.bitteMindestensEinGespraech'), 'error'); return false; }
      const r = await post(`/finetune/datasets/${ds.id}/sources`, { conversation_ids: chats.size ? [...chats] : null, contact_ids: contacts.size ? [...contacts] : null });
      toast(t('ft.beispieleUebernommen', { added: num(r.added) }));
      await refreshAll();
    });
  }

  async function prepareDataset() {
    try {
      const r = await post(`/finetune/datasets/${ds.id}/prepare`, {});
      toast(r.summary ? t('ft.aufbereitet', { summary: r.summary }) : t('ft.allesInOrdnungJedes'));
      await refreshAll();
    } catch (error) { toast(error.message, 'error'); }
  }

  async function pickTests() {
    const data = await get(`/finetune/datasets/${ds.id}/examples?limit=500`);
    const pool = data.items.filter((e) => e.approved && e.split !== 'test' && !['umformuliert', 'abgrenzung'].includes(e.origin));
    const count = Math.min(8, Math.max(0, Math.floor(pool.length / 8)));
    if (!count) { toast(t('ft.zuWenigeBeispieleUm'), 'error'); return; }
    const picked = pool.filter((_, i) => i % Math.floor(pool.length / count) === 0).slice(0, count).map((e) => e.id);
    await post(`/finetune/datasets/${ds.id}/bulk`, { ids: picked, action: 'test' });
    toast(t('ft.testfragenBeiseitegelegtSieGehen', { pickedCount: picked.length }));
    state.filter = 'test'; state.ids = null; drawChips();
    await refreshAll();
  }

  async function loadExamples() {
    const ids = state.ids ? `&ids=${state.ids.join(',')}` : '';
    const data = await get(`/finetune/datasets/${ds.id}/examples?limit=200&q=${encodeURIComponent(state.q)}&filter=${state.filter}${ids}`);
    Object.assign(state, { items: data.items, total: data.total });
    clear(list, data.items.length ? data.items.map(exampleRow) : h('div', { class: 'empty-search' }, icon('table', 22),
      ds.generating ? t('ft.dieErstenBeispieleErscheinen') : state.q || state.filter ? t('ft.keineTreffer') : t('ft.nochKeineBeispiele')),
    data.total > data.items.length ? h('p', { class: 'muted' }, t('ft.vonAngezeigtSucheGrenzt', { itemsCount: num(data.items.length), total: num(data.total) })) : null);
    drawBulk();
  }
  async function loadQuality() { try { state.quality = await get(`/finetune/datasets/${ds.id}/quality`); } catch { state.quality = null; } drawQuality(); }
  async function refreshStats() { ds = await get(`/finetune/datasets/${ds.id}`); drawTop(); }
  async function refreshAll() { await Promise.all([refreshStats(), loadQuality()]); await loadExamples(); }
  let typing = 0;
  search.addEventListener('input', () => { clearTimeout(typing); typing = setTimeout(() => { state.q = search.value; loadExamples(); }, 250); });
  drawTop();
  drawChips();
  await loadQuality();
  await loadExamples();
  poll(async () => {
    if (!ds.generating) return;
    ds = await get(`/finetune/datasets/${ds.id}`);
    whenDropdownsClosed(drawTop);
    if (!ds.generating) { loadQuality(); loadExamples(); }
  }, 1500);
}

// --- Training einrichten --------------------------------------------------------------------------
async function trainSetup(page, query) {
  const meta = await get('/finetune/meta');
  const usable = meta.datasets.filter((d) => d.approved >= 10);
  const parentJob = query.get('weiter') ? meta.jobs.find((j) => j.id === query.get('weiter')) : null;
  const exemplars = meta.exemplars || [];
  const exemplarOf = (key) => exemplars.find((e) => e.name === key);
  const firstExemplar = exemplarOf(query.get('exemplar') || parentJob?.params?.exemplar || '');
  const state = {
    exemplar: firstExemplar?.name || '',
    dataset: query.get('daten') || parentJob?.dataset_id || usable[0]?.id || '',
    model: firstExemplar?.base_key || parentJob?.base_key || meta.recommended || meta.models.find((m) => m.fit.level !== 'zu_gross')?.key || '',
    preset: 'ausgewogen', method: parentJob?.params?.method || 'lora', parent: parentJob?.id || '', plans: {}, overrides: {},
    when: query.get('wann') === 'nacht' ? 'nacht' : 'sofort', at: '', power: false, device: query.get('rechner') || '',
  };
  // Click datasets (screens and points) need a model that sees, everything else one that reads
  const seeing = () => Boolean(meta.datasets.find((d) => d.id === state.dataset)?.clicks);
  const choices = () => meta.models.filter((m) => Boolean(m.images) === seeing());
  function fitModel() {
    if (state.exemplar || state.parent || choices().some((m) => m.key === state.model)) return;
    state.model = (seeing() ? meta.recommended_images : meta.recommended) || choices()[0]?.key || '';
  }
  fitModel();
  const rigs = meta.devices.filter((d) => d.can_train);
  const where = h('div', { class: 'ft-where' });
  const isRig = () => state.device.startsWith('rechner:');
  const name = h('input', { type: 'text' });
  const grid = h('div', { class: 'ft-models pick' });
  const presets = h('div', { class: 'segmented ft-presets', role: 'tablist' });
  const durations = h('div', { class: 'segmented ft-durations', role: 'tablist' });
  const methods = h('div', { class: 'ft-methods' });
  const expert = h('div', { class: 'ft-expert-grid' });
  const schedule = h('div', { class: 'ft-schedule' });
  const summary = h('aside', { class: 'ft-summary glass' });
  const select = h('select', { onChange: () => { state.dataset = select.value; delete state.overrides.version_id; version.load(state.dataset); name.value = usable.find((d) => d.id === state.dataset)?.name || ''; fitModel(); refresh(); } },
    usable.map((d) => h('option', { value: d.id, selected: d.id === state.dataset }, t('ft.beispiele4', { name: d.name, approved: num(d.approved), v3: d.tests ? t('ft.testfragen2', { tests: d.tests }) : '' }))));
  const version = versionField((id) => { if (id) state.overrides.version_id = id; else delete state.overrides.version_id; refresh(); });
  if (query.get('version')) state.overrides.version_id = query.get('version');
  const reading = readingField(state.overrides, () => refresh());
  version.load(state.dataset, query.get('version') || '');
  const allParents = meta.jobs.filter((j) => j.status === 'fertig');
  let parents = [];
  const parentSelect = h('select', { onChange: () => { state.parent = parentSelect.value; const pj = parents.find((j) => j.id === state.parent); if (pj) { state.model = pj.base_key; state.method = pj.params.method || 'lora'; } refresh(); } });
  const parentField = h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('ft.aufbauenAuf')), parentSelect,
    h('span', { class: 'field-help' }, t('ft.weitertrainierenEinFertigesModell')));
  function fillParents() {  // beim Exemplar nur seine eigenen Trainings – ein neues Exemplar startet ohne
    parents = allParents.filter((j) => (state.exemplar ? j.params?.exemplar === state.exemplar : !j.params?.exemplar));
    if (state.parent && !parents.some((j) => j.id === state.parent)) state.parent = '';
    const ex = exemplarOf(state.exemplar);
    clear(parentSelect, h('option', { value: '' }, ex ? t('ft.vonVorneFrischAus', { base_label: ex.base_label }) : t('ft.neuVomBasismodell')),
      parents.map((j) => h('option', { value: j.id, selected: j.id === state.parent }, `${j.name} (${j.base_label}, ${j.method_label})`)));
    parentField.hidden = !parents.length;
  }
  const exemplarSelect = h('select', { 'aria-label': t('ft.wasWirdTrainiert'), onChange: () => {
    state.exemplar = exemplarSelect.value;
    const ex = exemplarOf(state.exemplar);
    if (ex) { state.model = ex.base_key; name.value = ex.label; }
    else name.value = usable.find((d) => d.id === state.dataset)?.name || '';
    name.disabled = !!ex;
    fillParents(); drawTarget(); refresh();
  } }, h('option', { value: '' }, t('ft.neuesEigenesModellEigener')),
    exemplars.map((e) => h('option', { value: e.name, selected: e.name === state.exemplar }, t('ft.exemplar', { label: e.label, base_label: e.base_label, v3: e.trained ? (e.datasets?.length ? t('ft.trainedWith', { datasets: e.datasets.join(', ') }) : t('ft.trainedState')) : t('ft.fresh') }))));
  const targetHelp = h('span', { class: 'field-help' });
  function drawTarget() {
    const ex = exemplarOf(state.exemplar);
    targetHelp.textContent = ex
      ? t('ft.dasTrainingGehoertNur', { label: ex.label, label2: ex.label, name: ex.name })
      : t('ft.gisLegtEinNeues');
  }
  page.append(back(state.dataset ? `#/feintuning/daten/${state.dataset}` : '#/feintuning', t('ft.zurueck')),
    head(t('ft.trainingStarten'), meta.plan_on && meta.plan_on !== 'hier' ? t('ft.laeuftAufSobaldGis', { plan_on: meta.plan_on }) : t('ft.basismodellMethodeUndGruendlichkeit')));
  if (!usable.length) {
    page.append(h('div', { class: 'empty glass' }, icon('table', 28), h('h2', {}, t('ft.nochKeinDatensatzBereit')), h('p', {}, t('ft.einTrainingBrauchtMindestens')),
      h('a', { class: 'btn primary', href: '#/feintuning/neu' }, t('ft.datensatzAnlegen'))));
    return;
  }
  name.value = firstExemplar ? firstExemplar.label : parentJob ? `${parentJob.name} v2` : usable.find((d) => d.id === state.dataset)?.name || '';
  name.disabled = !!firstExemplar;
  fillParents(); drawTarget();
  page.append(h('div', { class: 'ft-setup' },
    h('div', { class: 'ft-setup-main' },
      h('section', { class: 'panel glass' },
        exemplars.length ? h('label', { class: 'field ft-target' }, h('span', { class: 'field-label' }, t('ft.wasWirdTrainiert')), exemplarSelect, targetHelp) : null,
        h('div', { class: 'form-grid' },
          h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('ft.datensatz')), select),
          h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('ft.nameDesModells')), name)),
        version.field, parentField),
      rigs.some((d) => d.remote) ? h('h2', { class: 'section-title' }, icon('server', 18), t('ft.trainiertAuf')) : null,
      rigs.some((d) => d.remote) ? where : null,
      h('h2', { class: 'section-title' }, icon('layers', 18), t('ft.basismodell')), grid,
      h('h2', { class: 'section-title' }, icon('cpu', 18), t('ft.methode')), methods,
      h('h2', { class: 'section-title' }, icon('settings', 18), t('ft.gruendlichkeit')), presets,
      h('div', { class: 'ft-duration' }, h('span', { class: 'field-label' }, icon('clock', 14), t('ft.trainingsdauer')), durations,
        h('span', { class: 'field-help' }, t('ft.automatischSchritteNachStufe'))),
      reading.box,
      h('details', { class: 'panel glass ft-expert' }, h('summary', {}, icon('tool', 16), t('ft.expertenmodus'), h('small', {}, t('ft.lernrateRangDropoutZielschichten'))), expert),
      h('section', { class: 'panel glass' }, h('h3', {}, icon('clock', 16), t('ft.wannTrainieren')), schedule)),
    summary));

  let typing = 0;
  let starting = false;
  const requestId = (crypto.randomUUID?.() || `${Date.now()}-${Math.random()}`).replace(/[^A-Za-z0-9_-]/g, '');
  async function refresh() {
    state.plans = {};
    const errors = {};
    await Promise.all(choices().filter((m) => m.methods[state.method]?.allowed && (state.device || rigs.length > 1 || m.methods[state.method].fit !== 'zu_gross')).map(async (m) => {
      try {
        state.plans[m.key] = await post('/finetune/plan', { dataset_id: state.dataset, base_model: m.key, preset: state.preset, method: state.method, overrides: state.overrides, parent_id: m.key === state.model ? state.parent : '', device: state.device });
      } catch (error) { errors[m.key] = error.message; }
    }));
    state.errors = errors;
    draw();
  }
  const kept = ['version_id', ...READING_KEYS];  // chosen outside the expert mode
  function drawExpert(plan) {
    const p = plan?.params || {};
    const inputs = Object.entries(ADV_LABELS).map(([key, [label, help]]) => {
      const [lo, hi] = meta.advanced[key] || [0, 0];
      const input = h('input', { type: 'number', min: lo, max: hi, step: key === 'learning_rate' ? 'any' : key === 'dropout' || key === 'weight_decay' ? '0.01' : '1', value: state.overrides[key] ?? p[key] ?? '' });
      // Wert sofort übernehmen, nur das Neuberechnen warten lassen – sonst ging beim schnellen Wechsel ins nächste Feld der erste Wert verloren
      input.addEventListener('input', () => { if (input.value === '') delete state.overrides[key]; else state.overrides[key] = Number(input.value); clearTimeout(typing); typing = setTimeout(refresh, 500); });
      return h('label', { class: `field ${state.overrides[key] != null ? 'changed' : ''}` }, h('span', { class: 'field-label' }, label), input, help ? h('span', { class: 'field-help' }, help) : null);
    });
    const selects = Object.entries(CHOICE_LABELS).map(([key, [label, opts]]) => {
      const sel = h('select', {}, Object.entries(opts).map(([v, l]) => h('option', { value: v, selected: (state.overrides[key] ?? p[key]) === v }, l)));
      sel.addEventListener('change', () => { state.overrides[key] = sel.value; refresh(); });
      return h('label', { class: `field ${state.overrides[key] != null ? 'changed' : ''}` }, h('span', { class: 'field-label' }, label), sel);
    });
    const flag = (key, label, help) => {
      const box = h('input', { type: 'checkbox', checked: state.overrides[key] ?? p[key] ?? false });
      box.addEventListener('change', () => { state.overrides[key] = box.checked; refresh(); });
      return h('label', { class: 'field switch-field' }, h('div', {}, h('strong', {}, label), h('span', { class: 'field-help' }, help)), h('span', { class: 'switch' }, box, h('i')));
    };
    clear(expert, ...selects, ...inputs,
      flag('keep_best', t('ft.bestenZwischenstandBehalten'), t('ft.ergebnisIstDerStand')),
      flag('mask_prompt', t('ft.nurAntwortenLernen'), t('ft.dieFragenZaehlenNicht')),
      flag('grad_checkpoint', t('ft.speicherSparen'), t('ft.gradientCheckpointing30Langsamer')),
      flag('packing', t('ft.packingPC'), t('ft.mehrereBeispieleJeZeile')),
      Object.keys(state.overrides).some((key) => !kept.includes(key)) ? h('button', { class: 'btn small', type: 'button', onClick: () => { Object.keys(state.overrides).filter((key) => !kept.includes(key)).forEach((key) => delete state.overrides[key]); refresh(); } }, icon('retry', 13), t('ft.zuruecksetzen')) : null);
  }
  function drawSchedule() {
    const opt = (key, label) => h('button', { type: 'button', class: state.when === key ? 'active' : '', onClick: () => { state.when = key; drawSchedule(); draw(); } }, label);
    const at = h('input', { type: 'datetime-local', value: state.at, onChange: (e) => { state.at = e.target.value; } });
    const power = h('input', { type: 'checkbox', checked: state.power, onChange: (e) => { state.power = e.target.checked; } });
    clear(schedule, h('div', { class: 'segmented' }, opt('sofort', t('ft.sofort')), opt('nacht', t('night.option', { from: meta.night?.from || '', to: meta.night?.to || '' })), opt('zeit', t('ft.zuEinerZeit'))),
      state.when === 'zeit' ? at : null,
      state.when === 'nacht' ? h('p', { class: 'field-help' }, t('night.optionHelp')) : null,
      h('label', { class: 'field switch-field' }, h('div', {}, h('strong', {}, t('ft.nurAmNetzteil')), h('span', { class: 'field-help' }, t('ft.startetErstWennDas'))), h('span', { class: 'switch' }, power, h('i'))));
  }
  function startAfter() {
    if (state.when === 'zeit' && state.at) return new Date(state.at).getTime() / 1000;
    return null;
  }
  function variantsDialog() {
    const combos = [['schnell', 'lora'], ['ausgewogen', 'lora'], ['gruendlich', 'lora'], ['ausgewogen', 'dora']];
    const model = meta.models.find((m) => m.key === state.model);
    const picked = new Set(['schnell|lora', 'ausgewogen|lora', 'ausgewogen|dora']);
    sheet({
      title: t('ft.variantenVergleichen'), sheetClass: 'ft-modal',
      body: [h('p', { class: 'muted' }, t('ft.gisTrainiertNacheinanderMit', { v1: model?.label || '' })),
        h('div', { class: 'ft-kb-list compact' }, combos.map(([preset, method]) => {
          const key = `${preset}|${method}`;
          const allowed = model?.methods?.[method]?.allowed;
          return h('label', { class: `ft-kb ${picked.has(key) ? 'on' : ''}` }, h('input', { type: 'checkbox', checked: picked.has(key), disabled: !allowed, onChange: (e) => { if (e.target.checked) picked.add(key); else picked.delete(key); e.target.closest('label').classList.toggle('on', e.target.checked); } }),
            icon('layers', 15), h('span', {}, h('strong', {}, `${presetLabel(preset, meta.presets[preset].label)} · ${methodLabel(method, meta.methods[method].label)}`), h('small', {}, presetHint(preset, meta.presets[preset].hint))));
        }))],
      actions: [{ label: t('common.cancel') }, {
        label: t('ft.variantenStarten'), kind: 'primary',
        run: async (close) => {
          const variants = [...picked].map((k) => { const [preset, method] = k.split('|'); return { preset, method, overrides: state.overrides }; });
          const r = await post('/finetune/variants', { dataset_id: state.dataset, base_model: state.model, variants, name: name.value, start_after: startAfter(), night: state.when === 'nacht', device: state.device });
          close();
          navigate(`#/feintuning/vergleich/${r.group_id}`);
        },
      }],
    });
  }
  function drawWhere() {
    const opt = (id, label, sub, ic) => h('button', {
      type: 'button', class: `ft-where-opt ${state.device === id ? 'active' : ''}`,
      onClick: () => { state.device = id; drawWhere(); refresh(); },
    }, icon(ic, 18), h('span', {}, h('strong', {}, label), h('small', {}, sub)));
    clear(where,
      opt('', t('ft.automatisch'), t('ft.derErsteFreieRechner'), 'spark'),
      rigs.map((d) => opt(d.id, d.name,
        d.remote ? `${d.gpu || 'NVIDIA'}${d.vram_gb ? ` · ${gb(d.vram_gb)}` : ''} · ${!d.online ? 'offline' : d.busy ? 'trainiert gerade' : d.tools === 'bereit' ? 'bereit' : t('ft.wirdBeimStartEingerichtet')}`
          : `${d.chip || t('ft.mac')}${d.ram_gb ? ` · ${gb(d.ram_gb)}` : ''} · ${d.tools === 'bereit' ? 'bereit' : t('ft.werkzeugeFehlen')}`,
        d.remote ? 'server' : 'monitor')));
  }
  function draw() {
    clear(grid, withGroups(choices(), (m) => {
      const plan = state.plans[m.key];
      const method = m.methods[state.method];
      // The plan knows the computer that will train; `m.fit` only the one this page is shown for (the Mac says "too
      // big" for a 32B model that fits on the PC).
      const tooBig = plan ? plan.fit?.level === 'zu_gross' : method?.fit === 'zu_gross';
      const ex = exemplarOf(state.exemplar);
      const blocked = ex && m.key !== ex.base_key ? t('ft.copyIsBase', { label: ex.label, base: ex.base_label }) : !method?.allowed ? t('ft.nurLoRADoRA') : tooBig ? t('ft.zuGrossFuer', { v1: state.device ? t('ft.diesenRechner') : t('ft.dieseMethode') }) : '';
      const extra = plan ? h('p', { class: 'ft-eta' }, icon('clock', 13), t('ft.training2', { minutes: minutes(plan.est_seconds) }), plan.download_gb ? t('ft.download', { gb: gb(plan.download_gb) }) : t('ft.schonGeladen'), !m.adapter_ok || state.method !== 'lora' ? h('span', { class: 'pill' }, t('ft.mergedState')) : null)
        : h('p', {}, blocked || state.errors?.[m.key] || m.note);
      const card = modelCard(plan ? { ...m, fit: plan.fit } : m, extra, (picked) => { state.model = picked.key; draw(); }, state.model === m.key);
      if (blocked) { card.disabled = true; card.classList.add('blocked'); }
      return card;
    }));
    clear(methods, Object.entries(meta.methods).map(([key, mt]) => h('button', {
      type: 'button', class: `ft-method ${state.method === key ? 'active' : ''}`, disabled: state.parent && key !== state.method ? true : null,
      onClick: () => { state.method = key; refresh(); },
    }, h('strong', {}, methodLabel(key, mt.label)), h('small', {}, methodHint(key, mt.hint)))));
    clear(presets, Object.entries(meta.presets).map(([key, p]) => h('button', {
      type: 'button', class: state.preset === key ? 'active' : '', title: presetHint(key, p.hint),
      onClick: () => { state.preset = key; refresh(); },
    }, presetLabel(key, p.label))));
    clear(durations, Object.entries(meta.durations || { 0: t('ft.automatisch') }).map(([mins, label]) => h('button', {
      type: 'button', class: Number(state.overrides.minutes || 0) === Number(mins) ? 'active' : '',
      onClick: () => { if (Number(mins)) state.overrides.minutes = Number(mins); else delete state.overrides.minutes; refresh(); },
    }, t(`ftduration.${mins}`, null, label))));
    const plan = state.plans[state.model];
    const model = meta.models.find((m) => m.key === state.model);
    drawExpert(plan);
    reading.draw(plan);
    if (!plan || !model) { clear(summary, h('p', { class: 'muted' }, state.errors?.[state.model] || t('ft.bitteEinPassendesBasismodell'))); return; }
    const pp = plan.params;
    const start = h('button', {
      class: 'btn primary block', type: 'button', disabled: starting ? true : null,
      onClick: async () => {
        // Nur ein Training je Klick: Die Seite zeichnet die Schaltfläche neu (Pläne laden nach), darum merkt sich
        // `starting` den laufenden Start, und die Kennung lässt den Server einen doppelt angekommenen Start erkennen.
        if (starting) return;
        starting = true;
        start.disabled = true;
        try {
          const overrides = { ...state.overrides, only_on_power: state.power };
          const job = await post('/finetune/jobs', { dataset_id: state.dataset, base_model: state.model, preset: state.preset, name: name.value, method: state.method, overrides, parent_id: state.parent, start_after: startAfter(), night: state.when === 'nacht', device: state.device, request_id: requestId, exemplar: state.exemplar });
          navigate(`#/feintuning/training/${job.id}`);
        } catch (error) { toast(error.message, 'error'); start.disabled = false; starting = false; }
      },
    }, icon('play', 16), state.when === 'sofort' ? t('ft.trainingStarten') : t('ft.trainingPlanen'));
    const sched = { konstant: 'konstant', cosinus: t('ft.cosinusAufwaermschritte', { warmup: pp.warmup }) }[pp.schedule];
    clear(summary,
      h('span', { class: 'ft-eyebrow' }, t('ft.zusammenfassung')),
      h('h3', {}, model.label, h('span', { class: 'pill' }, plan.method_label)),
      h('div', { class: 'ft-big' }, h('strong', {}, minutes(plan.est_seconds)), h('span', {}, t('ft.geschaetzteTrainingszeit'))),
      h('dl', { class: 'ft-dl' },
        exemplarOf(state.exemplar) ? [h('dt', {}, t('ft.fuerExemplar')), h('dd', {}, t('ft.wirdDanachSelbstTrainiert', { label: exemplarOf(state.exemplar).label }))] : null,
        h('dt', {}, t('ft.trainiertAuf')), h('dd', {}, `${!state.device ? t('ft.automatischGeplantFuer') : ''}${plan.plan_on === 'hier' ? t('ft.diesenMac') : plan.plan_on || t('ft.denErstenFreienRechner')}${plan.backend === 'cuda' ? t('ft.nvidia', { v1: pp.quantize ? t('ft.qlora4Bit') : t('ft.bf16') }) : ''}`),
        h('dt', {}, t('ft.beispiele')), h('dd', {}, t('ft.trainingPruefung', { n_train: num(pp.n_train), n_valid: num(pp.n_valid), v3: pp.n_test ? t('ft.test', { n_test: num(pp.n_test) }) : '' })),
        pp.texts ? [h('dt', {}, t('read.first')), h('dd', {}, t('read.summary', { names: pp.texts.names.join(', '), steps: num(pp.texts.steps) }))] : null,
        pp.max_seq_length > 2048 ? [h('dt', {}, t('fttech.length')), h('dd', {}, t('fttech.lengthPlan', { n: num(pp.max_seq_length) }))] : null,
        h('dt', {}, t('ft.schritte')), h('dd', {}, t('ft.beispieleJedesGesehen', { iters: num(pp.iters), batch_size: pp.batch_size, repeats: num(Math.round(pp.repeats)) })),
        h('dt', {}, plan.method === 'full' ? t('ft.schichten') : plan.method_label), h('dd', {}, plan.method === 'full' ? t('ft.schichten2', { v1: pp.num_layers < 0 ? t('ft.allLayers') : pp.num_layers }) : t('ft.rangSchichten', { rank: pp.rank, v2: pp.num_layers < 0 ? t('ft.allLayers') : pp.num_layers, v3: CHOICE_LABELS.targets[1][pp.targets] })),
        h('dt', {}, t('ft.lernrate')), h('dd', {}, `${pp.learning_rate.toExponential(0)} · ${sched}${pp.loraplus ? t('ft.lora3', { loraplus: pp.loraplus }) : ''}`),
        plan.backend === 'cuda' && plan.method !== 'full' ? [h('dt', {}, t('ft.technik')), h('dd', {}, [pp.packing !== false ? t('ft.packing') : null, t('ft.verlustInStuecken'), t('ft.tokenMittel'), pp.neftune ? t('ft.neftune2', { neftune: pp.neftune }) : null].filter(Boolean).join(' · '))] : null,
        h('dt', {}, t('ft.stoppen')), h('dd', {}, pp.patience ? t('ft.fruehNachPruefungenOhne', { patience: pp.patience }) : t('ft.nachAllenSchritten'), pp.keep_best ? t('ft.besterStand2') : ''),
        h('dt', {}, t('ft.speicher')), h('dd', {}, t('ft.vonText', { gb: gb(plan.fit.need_gb), gb2: gb(plan.fit.usable_gb) })),
        pp.swap ? [h('dt', {}, t('fttech.swap')), h('dd', {}, t('fttech.swapPlan', { n: pp.swap, total: pp.layers_total }))] : null,
        h('dt', {}, t('ft.download2')), h('dd', {}, plan.download_gb ? t('ft.onceGb', { gb: gb(plan.download_gb) }) : t('ft.schonGeladen2')),
        h('dt', {}, t('ft.danach')), h('dd', {}, t('ft.bewertungVorherNachherIn', { v1: plan.deploy === 'fused' ? t('ft.verschmelzenKomprimierenUndAls') : t('ft.alsAdapter') }))),
      plan.notes.map((n) => h('p', { class: 'ft-note-line' }, icon('info', 13), n)),
      plan.fit.level === 'knapp' ? h('div', { class: 'callout warn' }, icon('alert', 15), h('span', {}, t('ft.knappDamitAllesIn'))) : null,
      isRig() ? (rigs.find((d) => d.id === state.device)?.tools === 'bereit' ? null : h('div', { class: 'callout' }, icon('download', 15), h('span', {}, t('ft.aufDiesemPCIst'))))
        : meta.tools?.ready || meta.plan_on !== 'hier' ? null : h('div', { class: 'callout warn' }, icon('download', 15), h('span', {}, t('ft.werkzeugeFehlenNochDas'))),
      start,
      state.parent ? null : h('button', { class: 'btn block', type: 'button', onClick: variantsDialog }, icon('chart', 15), t('ft.variantenVergleichen2')),
      h('p', { class: 'field-help' }, plan.backend === 'cuda' && state.device ? t('ft.derPCMussWaehrend')
        : t('ft.derMacBleibtWaehrend')));
  }
  drawWhere();
  drawSchedule();
  await refresh();
}

// --- Training live --------------------------------------------------------------------------------
async function jobView(page, id, poll) {
  let job = await get(`/finetune/jobs/${id}`);
  const body = h('div', { class: 'ft-body' });
  page.append(back('#/feintuning', t('ft.feintuning')), body);

  function phaseSteps() {
    const fused = (job.result?.deploy_mode || job.params.deploy) === 'fused' || job.phase === 'verschmelzen' || PHASE_GROUP[job.phase] === 'komprimieren';
    const PHASES = job.params.merge ? PHASES_MERGE.flatMap((x) => (x === 'verschmelzen' && !fused ? ['export'] : x === 'komprimieren' && !fused ? [] : x)) : PREFERENCE[job.params.objective] ? PHASES_DPO.filter((x) => (x !== 'referenz' || ['dpo', 'kto'].includes(job.params.objective)) && (x !== 'selbstpruefung' || job.params.objective !== 'grpo')).flatMap((x) => (fused && x === 'export' ? ['verschmelzen', 'komprimieren'] : x)) : (fused ? PHASES_FUSED : PHASES_ADAPTER).flatMap((x) => (x === 'training' && job.params.texts ? ['lesen', x] : x));
    const current = job.status === 'fertig' ? PHASES.length : PHASES.indexOf(PHASE_GROUP[job.phase] || job.phase);
    return h('ol', { class: 'ft-steps' }, PHASES.map((phase, i) => h('li', { class: i < current ? 'done' : i === current && job.status === 'laeuft' ? 'now' : '' },
      h('i', {}, i < current ? icon('check', 12) : i + 1), PHASE_SHORT[phase])));
  }

  function draw() {
    const p = job.progress || {};
    const r = job.result || {};
    const dl = isDownloading(job) ? p.download : null;
    const pct = job.status === 'fertig' ? 100 : dl ? dlPercent(dl) : p.iters ? Math.min(100, (100 * (p.iteration || 0)) / p.iters) : 0;
    const actions = [];
    if (job.status === 'laeuft' && job.can_finish) {  // 2026-12-08: vorzeitig beenden, trotzdem verschmelzen
      actions.push(h('button', { class: 'btn primary ft-finish-btn', type: 'button', onClick: () => finishNow() }, icon('check', 15), t('ft.jetztBeenden')));
    }
    if (job.status === 'laeuft' && job.finish_mode === 'beenden') {
      actions.push(h('span', { class: 'badge pending ft-finishing' }, h('span', { class: 'spinner' }), t('ft.wirdBeendet2')));
    }
    if (['wartet', 'laeuft'].includes(job.status)) {
      actions.push(h('button', {
        class: 'btn danger', type: 'button',
        onClick: async () => { if (await confirmDialog(t('ft.trainingAbbrechen'), t('ft.derBisherigeStandWird'), t('common.cancel'))) { job = await post(`/finetune/jobs/${id}/cancel`); draw(); } },
      }, icon('stop', 15), t('common.cancel')));
    }
    if (['fehler', 'abgebrochen', 'unterbrochen'].includes(job.status)) {
      const resumes = job.status !== 'fehler' && job.has_checkpoint;
      actions.push(h('button', { class: 'btn primary', type: 'button', onClick: async () => { job = await post(`/finetune/jobs/${id}/restart`); draw(); } },
        icon('retry', 15), job.status === 'fehler' ? t('ft.neuStarten') : resumes && job.checkpoint ? t('ft.fortsetzenAbSchritt', { checkpoint: num(job.checkpoint) }) : t('ft.fortsetzen')));
      if (job.can_finish) {
        actions.push(h('button', { class: 'btn', type: 'button', onClick: () => finishNow() }, icon('layers', 15), t('ft.mitZwischenstandFertigstellen')));
      }
    }
    if (job.status === 'fertig') {
      actions.push(h('a', { class: 'btn', href: `#/feintuning/training/neu?weiter=${job.id}` }, icon('refresh', 15), t('ft.weitertrainieren')));
      if (job.merge_with) actions.push(mergeLink([job.id], 'btn'));
    }
    const night = nightButton(job, (changed) => { job = changed; draw(); });
    if (night) actions.push(night);
    if (job.params.group_id) {
      actions.push(h('a', { class: 'btn', href: `#/feintuning/vergleich/${job.params.group_id}` }, icon('chart', 15), t('ft.vergleich2')));
    }
    actions.push(h('button', {
      class: 'icon-btn', type: 'button', title: t('common.delete'),
      onClick: async () => {
        if (!await confirmDialog(t('ft.trainingLoeschen'), r.deployed ? t('ft.auchDasModellWird', { model_name: job.model_name }) : t('ft.adapterUndVerlaufWerden'))) return;
        await del(`/finetune/jobs/${id}`);
        navigate('#/feintuning');
      },
    }, icon('trash', 16)));
    const live = !job.params.merge && (job.status === 'laeuft' || job.status === 'fertig' || (p.train || []).length);
    clear(body,
      head(job.name, job.params.merge ? [job.base_label, t('merge.merged'), job.device_name].filter(Boolean).join(' · ') : t('ft.datensatz2', { base_label: job.base_label, method_label: job.method_label, dataset_name: job.dataset_name, v4: r.data_version || job.params.version_number ? ` · ${t('versions.number', { n: r.data_version?.number || job.params.version_number })}` : '', v5: job.device_name ? ` · ${job.device_name}` : '' }), statusBadge(job), ...actions),
      trainedWith(),
      phaseSteps(),
      watchNotes(p),
      coolingLine(job),
      job.status === 'wartet' ? h('div', { class: 'ft-wait glass' }, icon(job.params.night ? 'moon' : job.waiting?.startsWith('geplant') ? 'clock' : 'monitor', 26), h('div', {},
        h('strong', {}, job.waiting ? job.waiting[0].toUpperCase() + job.waiting.slice(1) : t('ft.wartetAufEinenRechner')),
        h('p', {}, job.waiting?.startsWith('geplant') ? t('ft.gisStartetDasTraining2')
          : job.params.night ? t('night.waitHelp') : job.waiting === 'wartet aufs Netzteil' ? t('ft.sobaldDasMacBookAm')
            : t('ft.dasTrainingStartetAutomatisch')))) : null,
      job.error ? h('div', { class: 'callout warn' }, icon('alert', 16), h('span', {}, job.error)) : null,
      live ? h('div', { class: 'ft-live' },
        h('section', { class: 'ft-live-ring glass' }, ring(pct, job.status === 'fertig' ? t('ft.doneState') : dl ? (dl.total_bytes ? t('ft.basismodellLaedt') : t('ft.datei', { done: dl.done, total: dl.total })) : phaseLabel(job) || statusLabel(job)),
          dl ? h('div', { class: 'ft-live-facts' },
            h('div', {}, h('span', {}, t('ft.geladen')), h('strong', {}, dl.total_bytes ? (dl.bytes >= 1e9 ? `${bytes(dl.bytes).replace(' GB', '')} / ${bytes(dl.total_bytes)}` : `${bytes(dl.bytes)} / ${bytes(dl.total_bytes)}`) : dl.bytes ? bytes(dl.bytes) : '–')),
            h('div', {}, h('span', {}, t('ft.tempo')), h('strong', {}, dl.speed ? rate(dl.speed) : '–')),
            h('div', {}, h('span', {}, t('ft.restzeit')), h('strong', {}, dl.eta ? minutes(dl.eta) : '–')),
            h('div', {}, h('span', {}, t('ft.dateien')), h('strong', {}, dl.total ? `${num(dl.done)} / ${num(dl.total)}` : '–')))
            : h('div', { class: 'ft-live-facts' },
              h('div', {}, h('span', {}, t('ft.schritt3')), h('strong', {}, `${num(p.iteration || 0)} / ${num(p.iters || job.params.iters)}`)),
              h('div', {}, h('span', {}, t('ft.restzeit')), h('strong', {}, job.status === 'laeuft' && p.eta ? minutes(p.eta) : '–')),
              h('div', {}, h('span', {}, t('ft.tempo')), h('strong', {}, p.tokens_per_sec ? t('ft.tokS', { tokens_per_sec: num(p.tokens_per_sec) }) : '–')),
              PREFERENCE[job.params.objective]
                ? h('div', {}, h('span', {}, job.params.objective === 'grpo' ? t('fttech.rewardTile') : t('ft.richtigVorgezogen')), h('strong', {}, (p.val_accuracy ?? p.accuracy) != null ? `${Math.round((p.val_accuracy ?? p.accuracy) * 100)} ${job.params.objective === 'grpo' ? '/ 100' : '%'}` : '–'))
                : h('div', {}, h('span', {}, t('ft.speicher')), h('strong', {}, p.peak_memory ? gb(p.peak_memory) : '–')))),
        dl ? downloadPanel(dl) : h('section', { class: 'ft-live-chart glass' },
          h('div', { class: 'ft-chart-head' }, h('h3', {}, t('ft.lernkurve')),
            h('span', { class: 'ft-legend' }, h('i', { class: 'train' }), t('ft.training'), p.loss != null ? h('b', {}, p.loss.toFixed(3)) : null),
            h('span', { class: 'ft-legend' }, h('i', { class: 'val' }), t('ft.pruefung'), p.val_loss != null ? h('b', {}, p.val_loss.toFixed(3)) : null),
            p.best ? h('span', { class: 'ft-legend' }, h('i', { class: 'best' }), t('ft.besterStand3'), h('b', {}, p.best[1].toFixed(3))) : null),
          lossChart(p, { reading: job.params.texts?.steps || 0 }),
          h('p', { class: 'field-help' }, job.params.objective === 'grpo' ? t('fttech.rewardCurve') : t('ft.sinktDiePruefkurveMit')))) : null,
      mergePanel(job),
      readingPanel(job),
      job.phase === 'selbstpruefung' && p.selfplay ? h('div', { class: 'ft-selfplay glass' }, h('span', { class: 'spinner' }),
        h('div', {}, h('strong', {}, t('ft.dasModellBeantwortetTrainingsfragen', { asked: p.selfplay.asked, total: p.selfplay.total })),
          h('small', {}, t('ft.antwortenVerfehlenDieKernaussagen', { wrong: p.selfplay.wrong })),
          h('div', { class: 'ft-progress' }, h('i', { style: { width: `${p.selfplay.total ? (100 * p.selfplay.asked) / p.selfplay.total : 0}%` } })))) : null,
      job.params.autopilot ? h('a', { class: 'callout ft-ap-link', href: `#/feintuning/autopilot/${job.params.autopilot}` }, icon('spark', 15), h('span', {}, t('ft.teilEinesAutopilotLaufs', { v1: { suche: t('ft.einstellungssuche'), haupt: t('ft.haupttraining'), schwach: t('ft.schwaechenNachtrainieren'), praeferenz: t('ft.praeferenztraining') }[job.params.stage] || job.params.stage }))) : null,
      (p.technik || r.technik)?.objective === 'grpo' ? rewardPanel(r.technik || p.technik, p, job.status)
        : PREFERENCE[(p.technik || r.technik)?.objective] ? dpoPanel(r.technik || p.technik, p, job.status)
        : p.technik || r.technik ? techPanel(r.technik || p.technik, job.status) : null,
      job.status === 'fertig' ? deployPanel(r) : null,
      job.status === 'fertig' && r.finished_by_user ? h('p', { class: 'ft-note-line ft-finished-early' }, icon('check', 13),
        t('ft.vorzeitigBeendetBeiSchritt', { v1: num(r.finished_at_iteration || p.iteration || 0), v2: num(r.iters || p.iters || 0), v3: r.best_iteration ? t('ft.verschmolzenMitDemBesten', { best_iteration: num(r.best_iteration) }) : t('ft.verschmolzenMitDemLetzten'), v4: r.forced ? t('ft.dasTrainingReagierteNicht') : '' })) : null,
      ['fertig', 'fehler', 'abgebrochen', 'unterbrochen'].includes(job.status) ? storagePanel() : null,
      job.advice?.tips?.length ? advicePanel(job.advice) : null,
      r.eval ? evalPanel(r) : null,
      judgePanel(job, job.judge, job.is_admin, (run) => { job.judge = run; draw(); }),
      r.klick_eval?.count ? clickEvalPanel(r.klick_eval) : null,
      r.tool_eval?.count ? toolEvalPanel(r.tool_eval) : null,
      r.tool_bench?.count ? benchPanel(r.tool_bench) : null,
      (r.compare || []).length ? h('section', { class: 'ft-section' },
        h('h2', { class: 'section-title' }, icon('eye', 18), t('ft.vorherNachher'), h('small', {}, r.eval_on === 'test' ? t('ft.ihreTestfragenDasModell') : t('ft.fragenAusDenPruefbeispielen'))),
        h('div', { class: 'ft-compare' }, r.compare.map((c, i) => h('article', { class: 'ft-cmp glass' },
          h('p', { class: 'ft-cmp-q' }, icon('chat', 15), c.prompt),
          h('div', { class: 'ft-cmp-cols' },
            h('div', { class: 'before' }, h('span', {}, t('ft.vorherBasismodell'), c.score_before != null ? h('b', { class: `ft-score ${scoreClass(c.score_before)}` }, c.score_before) : null), h('p', {}, c.before || '–'), judgeNote(job.judge, i, 'before')),
            h('div', { class: 'after' }, h('span', {}, t('ft.nachherFeingetunt'), c.score_after != null ? h('b', { class: `ft-score ${scoreClass(c.score_after)}` }, c.score_after) : null), h('p', {}, c.after || '–'), judgeNote(job.judge, i, 'after'))),
          (c.missed || []).length ? h('p', { class: 'ft-missed' }, icon('alert', 12), t('ft.fehltNoch'), c.missed.join(', ')) : null,
          h('details', {}, h('summary', {}, t('ft.erwarteteAntwort')), h('p', {}, c.expected)))))) : null,
      paramsPanel(),
      r.compare_error ? h('p', { class: 'muted' }, t('ft.vergleichNichtMoeglich', { compare_error: r.compare_error })) : null);
  }

  async function finishNow() {
    const running = job.status === 'laeuft';
    const ok = await confirmDialog(running ? t('ft.jetztBeendenUndVerschmelzen') : t('ft.mitZwischenstandFertigstellen2'),
      running ? t('ft.dasTrainingHoertNach', { v1: job.model_label || job.name, v2: job.checkpoint ? t('ft.schritt4', { checkpoint: num(job.checkpoint) }) : '' })
        : t('ft.gisTrainiertNichtWeiter', { v1: job.checkpoint ? t('ft.schritt4', { checkpoint: num(job.checkpoint) }) : '' }),
      running ? t('ft.beendenUndVerschmelzen') : t('ft.fertigstellen'));
    if (!ok) return;
    try { job = await post(`/finetune/jobs/${id}/beenden`); draw(); toast(running ? t('ft.wirdBeendetDanachVerschmelzen') : t('ft.wirdAusDemZwischenstand')); } catch (error) { toast(error.message, 'error'); }
  }

  async function resumeNow() {
    const ok = await confirmDialog(t('ft.abZwischenstandNeuAnsetzen'), t('ft.gisBeendetDasHaengende', { v1: job.checkpoint ? t('ft.schritt4', { checkpoint: num(job.checkpoint) }) : '' }), t('ft.neuAnsetzen'));
    if (!ok) return;
    try { job = await post(`/finetune/jobs/${id}/neu-ansetzen`); draw(); toast(t('ft.wirdNeuAngesetzt')); } catch (error) { toast(error.message, 'error'); }
  }

  // Alle Datensätze, die im Modell stecken – auch die der Trainings, auf denen es aufbaut (z. B. OSINT nach „Deutsch und Werkzeuge“)
  function trainedWith() {
    const list = job.trained_with || [];
    if (!list.length) return null;
    return h('div', { class: 'ft-trained-with' }, h('span', { class: 'ft-trained-title' }, icon('table', 13), list.length > 1 ? t('ft.trainingsdatenImModell') : t('ft.trainingsdaten')),
      list.map((item, i) => [i ? icon('chevron', 11) : null, h(item.dataset_id ? 'a' : 'span', { class: `ft-trained-chip ${item.own ? 'own' : ''} ${item.preset === 'osint-recherche' ? 'osint' : ''}`, href: item.dataset_id ? `#/feintuning/daten/${item.dataset_id}` : undefined, title: item.own ? t('ft.diesesTraining') : t('ft.aus', { job: item.job }) },
        item.dataset, h('small', {}, t('ft.beispiele5', { examples: num(item.examples) })))]));
  }

  // Wache (seit 0.64): Lebenszeichen, Hänger, neu angesetzte Läufe, Beenden
  function watchNotes(p) {
    const notes = [];
    if (job.status === 'laeuft' && job.finish_mode === 'beenden') {
      notes.push(h('div', { class: 'callout ft-watch' }, icon('check', 15), h('span', {}, t('ft.wirdBeendetNachDem'))));
    } else if (job.status === 'laeuft' && job.silent > 180 && job.phase !== 'download') {
      notes.push(h('div', { class: 'callout warn ft-watch' }, icon('alert', 15),
        h('span', {}, t('ft.seitKeineRueckmeldungVom', { minutes: minutes(job.silent), v2: job.checkpoint ? t('ft.schritt4', { checkpoint: num(job.checkpoint) }) : '' })),
        h('button', { class: 'btn small', type: 'button', onClick: () => resumeNow() }, icon('retry', 13), t('ft.jetztNeuAnsetzen'))));
    }
    const restarts = p.restarts || [];
    if (restarts.length) {
      notes.push(h('div', { class: 'callout ft-watch ft-restarts' }, icon('retry', 15), h('div', {},
        h('strong', {}, restarts.length === 1 ? t('ft.einmalNeuAngesetzt') : t('ft.malNeuAngesetzt', { restartsCount: restarts.length })),
        restarts.slice(-3).map((x) => h('p', { class: 'small' }, t('ft.weiterAb', { v1: x.reason || t('ft.unterbrochen'), v2: x.from ? t('ft.schritt5', { from: num(x.from) }) : t('ft.demAnfang') }))),
        p.resumed ? h('p', { class: 'small muted' }, t(p.resumed.exact ? 'fttech.resumedExact' : 'fttech.resumedAdapter', { step: num(p.resumed.iteration) })) : null)));
    }
    return notes.length ? h('div', { class: 'ft-watch-notes' }, notes) : null;
  }

  // Wo liegt das Modell? (2026-12-08) – zum Woanders-Trainieren und Zurückkopieren
  let storage = null;
  function storagePanel() {
    const box = h('details', { class: 'panel glass ft-storage', open: storage?.open || undefined, onToggle: (e) => { if (storage) storage.open = e.target.open; } },
      h('summary', {}, icon('folder', 15), t('ft.ablageAufDemRechner'), h('small', {}, t('ft.woDasModellLiegt'))));
    const inner = h('div', { class: 'ft-storage-body' }, h('p', { class: 'muted small' }, t('ft.laedt')));
    box.append(inner);
    const fill = (data) => {
      const copy = (text) => h('button', { class: 'icon-btn ft-copy-path', type: 'button', title: t('ft.pfadKopieren'), onClick: async () => {
        try { await navigator.clipboard.writeText(text); toast(t('ft.pfadKopiert')); } catch { toast(t('ft.kopierenNichtMoeglichPfad'), 'error'); }
      } }, icon('copy', 14));
      const exchange = data.places.find((x) => x.exchange);
      clear(inner,
        h('p', { class: 'ft-storage-where' }, icon(data.system === 'Windows' ? 'monitor' : 'cpu', 14), ` ${data.device_name} · ${data.system}`, data.reachable ? null : h('span', { class: 'muted' }, t('ft.geradeNichtErreichbarZuletzt'))),
        data.places.map((pl) => h('div', { class: `ft-place ${pl.exchange ? 'exchange' : ''}` },
          h('div', { class: 'ft-place-head' }, h('strong', {}, pl.label), pl.exchange ? h('span', { class: 'pill' }, t('ft.zumAustauschen')) : null),
          h('div', { class: 'ft-path' }, h('code', {}, pl.path), copy(pl.path)),
          (pl.files || []).length ? h('ul', { class: 'ft-place-files' }, pl.files.map((f) => h('li', {}, h('code', {}, f.name), h('small', {}, bytes(f.bytes))))) : null,
          h('p', { class: 'field-help' }, pl.what),
          pl.convertible ? h('button', { class: 'btn small', type: 'button', onClick: async (e) => {
            e.target.disabled = true;
            try { storage = { ...(await post(`/finetune/jobs/${id}/ablage/peft`)), open: true }; fill(storage); toast(t('ft.peftFassungAngelegt')); } catch (error) { toast(error.message, 'error'); e.target.disabled = false; }
          } }, icon('layers', 13), t('ft.peftFassungAnlegen')) : null)),
        h('div', { class: 'ft-storage-howto' },
          h('h4', {}, t('ft.woandersWeitertrainieren')),
          h('ol', {},
            h('li', {}, t('ft.basismodell3'), h('code', {}, data.base_repo || data.base_label), data.base_mlx && data.system === 'macOS' ? [t('ft.mac2'), h('code', {}, data.base_mlx), ')'] : null),
            h('li', {}, t('ft.adapterAusDemOrdner'), data.method === 'lora' ? t('ft.loraPEFTFormat') : ` (${data.method_label})`, '.'),
            data.dataset_id ? h('li', {}, t('ft.trainingsdaten2'), h('a', { href: `/api/finetune/datasets/${data.dataset_id}/export`, download: '' }, t('ft.alsJSONL', { dataset_name: data.dataset_name })), '.') : null,
            h('li', {}, t('ft.danachDieZweiDateien'), h('code', {}, exchange ? exchange.path : t('ft.denAdapterOrdner')), t('ft.kopierenUndUebernehmen')))),
        job.status === 'fertig' ? h('button', { class: 'btn primary', type: 'button', onClick: async (e) => {
          if (!await confirmDialog(t('ft.ausDemOrdnerUebernehmen'), t('ft.gisNimmtDenAdapter', { model_name: job.model_name }), t('ft.uebernehmen'))) return;
          e.target.disabled = true;
          try { job = await post(`/finetune/jobs/${id}/aus-ordner`); storage = null; draw(); toast(t('ft.uebernommenUndNeuBereitgestellt')); } catch (error) { toast(error.message, 'error'); e.target.disabled = false; }
        } }, icon('upload', 15), t('ft.ausDemOrdnerUebernehmen2')) : null,
        job.result?.from_folder ? h('p', { class: 'ft-note-line' }, icon('check', 13), `${job.result.from_folder} ${relTime(job.result.from_folder_at)}`) : null);
    };
    if (storage) fill(storage);
    else get(`/finetune/jobs/${id}/ablage`).then((data) => { storage = { ...data, open: box.open }; fill(storage); }).catch((error) => clear(inner, h('p', { class: 'error-line' }, error.message)));
    return box;
  }

  function downloadPanel(d) {
    const files = d.files || [];
    return h('section', { class: 'ft-live-chart ft-download glass' },
      h('div', { class: 'ft-chart-head' }, h('h3', {}, t('ft.basismodellWirdGeladen')), d.repo ? h('span', { class: 'pill' }, d.repo) : null),
      h('p', { class: 'ft-dl-what' }, icon('info', 14), h('span', {}, t('ft.gisLaedtGeradeDas', { v1: d.repo ? ` ${repoShort(d.repo)}` : '', v2: ` (${d.total_bytes ? t('ft.sizeOnce', { size: bytes(d.total_bytes) }) : t('ft.once')})` }))),
      d.stalled ? h('div', { class: 'callout warn' }, icon('alert', 15), h('span', {}, t('ft.seitKommtNichtsMehr', { minutes: minutes(d.stalled) }))) : null,
      !d.stalled && d.note ? h('div', { class: 'callout' }, icon('retry', 15), h('span', {}, d.note)) : null,
      files.length ? h('ul', { class: 'ft-dl-files' }, files.map((f) => h('li', {},
        h('div', { class: 'ft-dl-row' }, h('strong', {}, f.name), h('span', {}, !f.bytes ? t('ft.wartet', { bytes: bytes(f.total) }) : [f.total ? `${bytes(f.bytes)} / ${bytes(f.total)}` : bytes(f.bytes), f.speed ? rate(f.speed) : ''].filter(Boolean).join(' · '))),
        h('div', { class: 'ft-progress' }, h('i', { style: { width: `${f.total ? Math.min(100, (100 * f.bytes) / f.total) : 0}%` } })))))
        : h('p', { class: 'field-help' }, d.total_bytes ? t('ft.kleineDateienKonfigurationTokenizer') : t('ft.dieGroesseMeldetErst')),
      h('p', { class: 'field-help' }, t('ft.grossSindNurDie')));
  }

  function dpoPanel(task, p, status) {
    const kinds = Object.entries(task.pair_kinds || {}).filter(([, n]) => n).sort((a, b) => b[1] - a[1]);
    const total = kinds.reduce((sum, [, n]) => sum + n, 0) || 1;
    const acc = task.accuracy ?? p.val_accuracy;
    return h('section', { class: 'ft-tech ft-dpo glass' },
      h('div', { class: 'ft-tech-head' }, h('h3', {}, icon('spark', 15), t('fttech.prefTitle', { name: PREFERENCE[task.objective] || 'DPO' })),
        acc != null ? h('span', { class: 'ft-tech-fill' }, t(task.objective === 'kto' ? 'fttech.prefAccuracyKto' : 'fttech.prefAccuracy', { n: Math.round(acc * 100) })) : null),
      h('p', { class: 'field-help' }, task.objective === 'kto' ? t('fttech.prefThumbs', { up: num(task.thumbs_up || 0), down: num((task.pairs || 0) - (task.thumbs_up || 0)), beta: Number(task.beta ?? 0.1).toLocaleString(locale()) })
        : t('fttech.prefPairs', { n: num(task.pairs || 0), beta: Number(task.beta ?? 0.1).toLocaleString(locale()) })),
      h('div', { class: 'ft-dpo-kinds' }, kinds.map(([k, n]) => h('div', { class: `ft-dpo-kind ${k}` },
        h('span', {}, KIND_TEXT[k] || k), h('div', {}, h('i', { style: { width: `${(100 * n) / total}%` } })), h('b', {}, num(n))))),
      task.self_play_wrong ? h('p', { class: 'ft-note-line' }, icon('info', 13), t('ft.eigeneAntwortenDesModells', { self_play_wrong: num(task.self_play_wrong) })) : null,
      status === 'laeuft' ? null : h('p', { class: 'field-help' }, t('ft.testfragenWerdenDafuerNie')));
  }

  /** Training with rewards (roadmap T9): kinds of tasks, points, and the attempts at the task the model learned most from. */
  function rewardPanel(task, p, status) {
    const kinds = Object.entries(task.task_kinds || {}).filter(([, n]) => n);
    const most = Math.max(1, ...kinds.map(([, n]) => n));
    const points = task.accuracy ?? p.val_accuracy;
    const { example, groups, useful } = p.rewards || {};
    const attempt = (kind, a) => h('div', { class: kind }, h('span', {}, t(kind === 'after' ? 'fttech.rewardBest' : 'fttech.rewardWorst'),
      h('b', { class: `ft-score ${scoreClass(Math.round(a.points * 100))}` }, Math.round(a.points * 100))), h('p', {}, a.text || '–'), h('small', {}, a.note));
    return h('section', { class: 'ft-tech ft-dpo ft-reward glass' },
      h('div', { class: 'ft-tech-head' }, h('h3', {}, icon('star', 15), t('fttech.rewardTitle')),
        points != null ? h('span', { class: 'ft-tech-fill' }, t('fttech.rewardPoints', { n: Math.round(points * 100) })) : null),
      h('p', { class: 'field-help' }, t('fttech.rewardText', { n: num(task.tasks || 0), samples: task.samples || 0 })),
      h('div', { class: 'ft-dpo-kinds' }, kinds.map(([k, n]) => h('div', { class: 'ft-dpo-kind' },
        h('span', {}, t(`fttech.task_${k}`)), h('div', {}, h('i', { style: { width: `${(100 * n) / most}%` } })), h('b', {}, num(n))))),
      example ? h('div', { class: 'ft-reward-example' },
        h('strong', {}, t(status === 'laeuft' ? 'fttech.rewardNow' : 'fttech.rewardLast')),
        h('p', { class: 'ft-cmp-q' }, icon('chat', 15), example.question.split('\n')[0]),
        example.question.includes('\n') ? h('p', { class: 'field-help ft-reward-given' }, example.question.split('\n').slice(1).join('\n').trim()) : null,
        h('div', { class: 'ft-reward-dots', role: 'img', 'aria-label': t('fttech.rewardDots', { list: example.points.map((x) => Math.round(x * 100)).join(', ') }) },
          example.points.map((x) => h('i', { class: scoreClass(Math.round(x * 100)) }, Math.round(x * 100)))),
        h('div', { class: 'ft-cmp-cols' }, attempt('after', example.best), attempt('before', example.worst))) : null,
      groups ? h('p', { class: 'ft-note-line' }, icon('info', 13), t('fttech.rewardUseful', { useful: num(useful), groups: num(groups) })) : null,
      task.kept_start ? h('p', { class: 'ft-note-line' }, icon('alert', 13), t('fttech.rewardKept')) : null);
  }

  function techPanel(task, status) {
    const pct = (v) => `${Math.round(v * 100)} %`;
    const chip = (on, label, help) => h('span', { class: `ft-tech-chip ${on ? 'on' : 'off'}`, title: help }, icon(on ? 'check' : 'x', 12), label);
    return h('section', { class: 'ft-tech glass' },
      h('div', { class: 'ft-tech-head' }, h('h3', {}, icon('bolt', 15), t('ft.trainingstechnik')),
        task.fill != null ? h('span', { class: 'ft-tech-fill' }, h('strong', {}, pct(task.fill)), task.fill_plain != null ? t('ft.auslastungStattOhnePacking', { pct: pct(task.fill_plain) }) : t('ft.auslastung')) : null),
      h('div', { class: 'ft-tech-chips' },
        chip(task.packing, t('ft.packing'), task.packing_note || t('ft.mehrereBeispieleJeZeile2')),
        chip(task.chunked_loss, t('ft.verlustInStuecken'), task.chunked_note || t('ft.ausgabekopfNurFuerGelernte')),
        chip(task.token_norm, t('ft.tokenMittel'), t('ft.beimSammelnUeberTeil')),
        task.neftune ? chip(true, t('ft.neftune2', { neftune: task.neftune }), t('ft.rauschenAufDieEingaben')) : null,
        task.loraplus ? chip(true, t('ft.lora4', { loraplus: task.loraplus }), t('ft.bMatrizenMitHoeherer')) : null,
        task.swap ? chip(true, t('fttech.swapChip', { n: task.swap, total: task.swap_total }), t('fttech.swapHelp')) : null),
      [task.packing_note ? t('ft.packing2', { packing_note: task.packing_note }) : '', task.chunked_note ? t('ft.verlustInStuecken2', { chunked_note: task.chunked_note }) : '',
        task.eos_added ? t('ft.beispielenFehlteDieEndmarke', { eos_added: num(task.eos_added) }) : '',
        task.truncated ? t('ft.beispieleWarenLaengerAls', { truncated: num(task.truncated) }) : '',
        task.skipped ? t('ft.beispieleOhneLernbareAntwort', { skipped: num(task.skipped) }) : ''].filter(Boolean).map((line) => h('p', { class: 'field-help' }, line)),
      status === 'laeuft' ? null : h('p', { class: 'field-help' }, t('ft.wieBeiUnslothAxolotl')));
  }

  function evalPanel(r) {
    const ev = r.eval;
    const bar = (label, value, cls) => h('div', { class: 'ft-eval-bar' }, h('span', {}, label), h('div', {}, h('i', { class: cls, style: { width: `${value}%` } })), h('b', {}, value));
    return h('section', { class: 'ft-eval glass' },
      h('div', { class: 'ft-eval-score' }, h('span', { class: 'ft-eyebrow' }, t('ft.bewertung')),
        h('div', { class: 'ft-eval-nums' }, h('strong', { class: scoreClass(ev.before) }, ev.before), icon('chevron', 18), h('strong', { class: scoreClass(ev.after) }, ev.after)),
        h('span', { class: `ft-delta ${ev.delta >= 0 ? 'up' : 'down'}` }, t('ft.punkte2', { v1: ev.delta >= 0 ? '+' : '', delta: ev.delta }))),
      h('div', { class: 'ft-eval-main' },
        h('p', { class: 'ft-verdict' }, ev.verdict),
        bar(t('ft.vorher'), ev.before, 'before'), bar(t('ft.nachher'), ev.after, 'after'),
        h('p', { class: 'field-help' }, t('ft.besserSchlechterPunkteKernaussagen', { count: ev.count, v2: r.eval_on === 'test' ? t('ft.testfragen') : t('ft.prueffragen'), better: ev.better, worse: ev.worse })),
        r.stopped_early || r.best_iteration ? h('p', { class: 'ft-note-line' }, icon('info', 13),
          r.stopped_early ? t('ft.fruehGestopptDerPruefverlust', {  }) : '', r.best_iteration ? t('ft.ergebnisIstDerBeste', { best_iteration: r.best_iteration }) : '') : null));
  }

  function advicePanel(a) {
    const run = async (tip, btn) => {
      const act = tip.action || {};
      if (act.kind === 'link') { navigate(act.href); return; }
      if (['weiter', 'neu'].includes(act.kind) && !await confirmDialog(tip.button, t('ft.gisLegtDafuerEin', { text: tip.text }), t('ft.starten'))) return;
      btn.disabled = true;
      try {
        const res = await post(`/finetune/jobs/${id}/advice`, { key: tip.key });
        if (['weiter', 'neu'].includes(act.kind)) { toast(t('ft.neuesTrainingAngelegt')); navigate(`#/feintuning/training/${res.job.id}`); return; }
        job = await get(`/finetune/jobs/${id}`); draw(); toast(act.kind === 'probe' ? t('ft.probelaufWiederholt') : t('ft.erneutBereitgestellt'));
      } catch (error) { toast(error.message, 'error'); btn.disabled = false; }
    };
    return h('section', { class: `ft-advice glass ${a.level}` },
      h('div', { class: 'ft-advice-head' }, h('span', { class: 'ft-eyebrow' }, icon('spark', 13), t('ft.trainingsberatung')), h('strong', {}, a.headline)),
      h('div', { class: 'ft-advice-tips' }, a.tips.map((item) => {
        const btn = item.action ? h('button', { class: `btn ${item.kind === 'gut' ? 'primary' : ''}`, type: 'button' }, icon(item.action.kind === 'link' ? 'external' : item.action.kind === 'weiter' ? 'refresh' : item.action.kind === 'probe' ? 'play' : 'retry', 14), item.button) : null;
        if (btn) btn.addEventListener('click', () => run(item, btn));
        return h('article', { class: `ft-tip ${item.kind}` }, h('span', { class: 'ft-tip-icon' }, icon(TIP_ICONS[item.kind] || 'info', 16)),
          h('div', {}, h('strong', {}, item.title), h('p', {}, item.text), btn));
      })));
  }

  function clickEvalPanel(k) {
    const delta = k.after - k.before;
    return h('section', { class: 'ft-section' },
      h('h2', { class: 'section-title' }, icon('target', 18), t('fttech.klickTitle'), h('small', {}, t('fttech.klickSub', { n: k.count }))),
      h('div', { class: 'ft-eval glass ft-klickeval' },
        h('div', { class: 'ft-eval-score' }, h('span', { class: 'ft-eyebrow' }, t('fttech.klickHits')),
          h('div', { class: 'ft-eval-nums' }, h('strong', { class: scoreClass(k.before) }, `${k.before} %`), icon('chevron', 18), h('strong', { class: scoreClass(k.after) }, `${k.after} %`)),
          h('span', { class: `ft-delta ${delta >= 0 ? 'up' : 'down'}` }, t('fttech.klickDelta', { n: `${delta >= 0 ? '+' : ''}${delta}` }))),
        h('div', { class: 'ft-eval-main' },
          h('p', { class: 'ft-verdict' }, k.traps_clicked ? t('fttech.klickTraps', { n: k.traps_clicked, total: k.traps }) : t('fttech.klickNoTraps', { total: k.traps })),
          h('p', { class: 'field-help' }, t('fttech.klickHelp')),
          h('div', { class: 'ft-klick-legend' }, h('span', { class: 'box' }, t('fttech.klickTarget')), h('span', { class: 'before' }, t('fttech.klickBefore')), h('span', { class: 'after' }, t('fttech.klickAfter'))),
          h('div', { class: 'ft-klick-rows' }, k.rows.map((row) => h('article', { class: 'ft-klick-row' },
            h('p', { class: 'ft-tool-q' }, row.frage),
            clickScreen(row.bild, row, row.frage),
            h('p', { class: 'ft-klick-verdict' }, clickVerdict('fttech.klickBefore', row.vorher), clickVerdict('fttech.klickAfter', row.nachher))))))));
  }

  function clickVerdict(label, side) {
    const text = side.punkt ? t(side.ok ? 'fttech.klickHit' : 'fttech.klickMiss') : side.ok ? t('fttech.klickRefused') : t('fttech.klickNone');
    return h('span', { class: side.ok ? 'good' : 'bad' }, icon(side.ok ? 'check' : 'x', 13), `${t(label)}: ${text}`);
  }

  function toolEvalPanel(te) {
    return h('section', { class: 'ft-section' },
      h('h2', { class: 'section-title' }, icon('tool', 18), t('ft.werkzeugeVorherNachher'), h('small', {}, t('ft.werkzeugAblaeufeDieDas'))),
      h('div', { class: 'ft-eval glass ft-tooleval' },
        h('div', { class: 'ft-eval-score' }, h('span', { class: 'ft-eyebrow' }, t('ft.toolCalling')),
          h('div', { class: 'ft-eval-nums' }, h('strong', { class: scoreClass(te.before) }, te.before), icon('chevron', 18), h('strong', { class: scoreClass(te.after) }, te.after)),
          h('span', { class: `ft-delta ${te.delta >= 0 ? 'up' : 'down'}` }, t('ft.punkte2', { v1: te.delta >= 0 ? '+' : '', delta: te.delta }))),
        h('div', { class: 'ft-eval-main' },
          h('p', { class: 'ft-verdict' }, te.verdict),
          h('p', { class: 'field-help' }, t('ft.vonAufrufenGanzRichtig', { right_before: te.right_before, right_after: te.right_after, count: te.count })),
          h('div', { class: 'ft-tool-rows' }, te.rows.map((row) => h('div', { class: 'ft-tool-row' },
            h('p', { class: 'ft-tool-q' }, row.prompt),
            h('div', { class: 'ft-tool-calls' },
              h('span', {}, h('small', {}, t('ft.erwartet')), h('code', {}, row.expected)),
              h('span', { class: VERDICT_CLASS[row.verdict_before] }, h('small', {}, t('ft.vorher')), h('code', {}, row.before), h('em', {}, row.note_before)),
              h('span', { class: VERDICT_CLASS[row.verdict_after] }, h('small', {}, t('ft.nachher')), h('code', {}, row.after), h('em', {}, row.note_after)))))))));
  }

  function probeLine(r) {
    const pr = r.probe;
    if (!pr) return null;
    const ok = pr.status === 'ok';
    const tools = pr.tools;
    const again = h('button', { class: 'btn small', type: 'button' }, icon('play', 13), t('ft.erneutPruefen'));
    again.addEventListener('click', async () => {
      again.disabled = true;
      try { job = await post(`/finetune/jobs/${id}/probe`); draw(); } catch (error) { toast(error.message, 'error'); again.disabled = false; }
    });
    return h('div', { class: 'ft-probe' },
      h('span', { class: `ft-probe-chip ${ok ? 'ok' : pr.status === 'nicht_geprueft' ? '' : 'bad'}` }, icon(ok ? 'check' : 'alert', 12), t('ft.probelauf2', { v1: PROBE_TEXT[pr.status] || pr.status, v2: pr.seconds ? ` · ${Number(pr.seconds).toLocaleString(locale())} s` : '' })),
      tools ? h('span', { class: `ft-probe-chip ${tools.status === 'ok' ? 'ok' : 'bad'}`, title: tools.note || '' }, icon(tools.status === 'ok' ? 'tool' : 'alert', 12), TOOL_PROBE_TEXT[tools.status] || tools.status, tools.call && tools.status === 'ok' ? h('code', {}, tools.call) : null) : null,
      again,
      pr.answer ? h('details', { class: 'ft-probe-answer' }, h('summary', {}, t('ft.frage2', { v1: pr.question || '–' })), h('p', {}, pr.answer)) : pr.note && !ok ? h('p', { class: 'ft-probe-note' }, pr.note) : null);
  }

  function paramsPanel() {
    if (job.params.merge) return null;
    const p = job.params || {};
    const rows = [[t('ft.methode'), job.method_label], [t('ft.voreinstellung'), meta_preset(p.preset)], [t('ft.durchlaeufe'), p.epochs], [t('ft.schritte'), p.iters], [t('ft.batch'), p.batch_size],
      [t('ft.rang'), p.rank], [t('ft.lernrate'), p.learning_rate?.toExponential?.(0)], [t('ft.verlauf'), p.schedule], [t('ft.dropout'), p.dropout], [t('ft.zielschichten'), p.targets],
      [t('ft.optimierer'), p.optimizer], [t('ft.fruehesStoppen'), p.patience || 'aus'], [t('ft.maxLaenge'), p.max_seq_length], [t('ft.zufallswert'), p.seed], [t('fttech.quant'), QUANT_LABELS()[p.quant]]].filter(([, v]) => v != null && v !== '');
    return h('details', { class: 'panel glass ft-params' }, h('summary', {}, icon('settings', 15), t('ft.einstellungenDiesesTrainings')),
      h('dl', { class: 'ft-dl cols' }, rows.flatMap(([k, v]) => [h('dt', {}, k), h('dd', {}, String(v))])));
  }
  const meta_preset = (key) => ({ schnell: t('ft.schnell'), ausgewogen: t('ft.ausgewogen'), gruendlich: t('ft.gruendlich'), intensiv: t('ft.sehrGruendlich') }[key] || key);

  function renameDialog() {
    const label = h('input', { type: 'text', value: job.model_label || '', placeholder: t('ft.zBGis'), maxlength: 40 });
    const tech = h('input', { type: 'text', placeholder: t('ft.wirdAusDemNamen'), spellcheck: 'false' });
    const preview = h('code', {}, '');
    const slugify = (item) => item.toLowerCase().replace(/[\u00e4\u00e6]/g, 'ae').replace(/[\u00f6\u00f8]/g, 'oe').replace(/\u00fc/g, 'ue').replace(/\u00df/g, 'ss').replace(/\u00e5/g, 'aa').replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40) || 'modell';
    const update = () => { preview.textContent = `ollama:${tech.value.trim() || slugify(label.value)}`; };
    label.addEventListener('input', update); tech.addEventListener('input', update); update();
    modal(t('ft.modellUmbenennen'), [
      h('p', { class: 'muted' }, t('ft.bisherOllamaDerNeue', { v1: job.model_label || job.name, model_name: job.model_name })),
      h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('ft.neuerName')), label),
      h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('ft.technischeKennungOptional')), tech,
        h('span', { class: 'field-help' }, t('ft.ollamaErlaubtNurKleinbuchstaben'), preview)),
    ], t('common.rename'), async () => {
      if (!label.value.trim()) { toast(t('ft.bitteEinenNamenEingeben'), 'error'); return false; }
      const res = await post('/finetune/models/rename', { model: job.model_name, label: label.value, name: tech.value.trim() });
      toast(t('ft.umbenanntInOllama', { label: res.label, model: res.model, v3: res.notes.length ? ` ${res.notes.join(' ')}` : '' }));
      job = await get(`/finetune/jobs/${job.id}`); draw();
    });
  }

  function copiesLine() {
    const copies = job.copies || [];
    if (!copies.length) return null;
    const label = { ok: 'bereit', laeuft: t('ft.wirdUebertragen'), fehler: 'fehlgeschlagen' };
    return h('div', { class: 'ft-copies' }, h('span', { class: 'ft-copies-title' }, icon('layers', 13), t('ft.auchAuf')),
      copies.map((c) => h('span', { class: `ft-copy ${c.status}`, title: c.error || '' },
        icon(c.status === 'ok' ? 'check' : c.status === 'fehler' ? 'alert' : 'refresh', 12), ` ${c.name} – ${label[c.status] || c.status}`)));
  }

  // Another compression for the finished model (T14): Ægis builds the file again in the background
  function compressDialog() {
    const now = job.result.gguf?.quant;
    actionSheet({
      title: t('fttech.recompress'),
      actions: Object.entries(QUANT_LABELS()).map(([value, label]) => ({
        label: value === now ? t('fttech.quantNow', { label }) : label, icon: value === now ? 'check' : 'layers',
        run: async () => { job = await post(`/finetune/jobs/${id}/komprimierung`, { quant: value }); draw(); toast(t('fttech.rebuildStarted')); },
      })),
    });
  }

  function deployPanel(r) {
    if (r.deployed) {
      return h('section', { class: 'ft-deploy ok glass' }, h('span', { class: 'ft-deploy-icon' }, icon('check', 22)),
        h('div', {}, h('strong', {}, job.model_label ? t('ft.imLokalModusBereit', { model_label: job.model_label }) : t('ft.imLokalModusBereit2')), h('p', {}, h('code', {}, `ollama:${job.model_name}`), r.deploy_mode === 'fused' ? t('ft.eigenstaendigesModell', { v1: job.gguf_text ? `, ${job.gguf_text}` : ` (${t('ft.mergedState')})` }) : t('ft.adapterMBAuf', { adapter_mb: r.adapter_mb, base_ollama: job.base_ollama }))),
        h('div', { class: 'ft-deploy-actions' },
          job.rebuilding ? null : h('button', { class: 'btn', type: 'button', onClick: () => compressDialog() }, icon('layers', 15), t('fttech.recompress')),
          h('button', { class: 'btn', type: 'button', onClick: () => renameDialog() }, icon('edit', 15), t('common.rename')),
          h('a', { class: 'btn primary', href: `#/chat?modell=${encodeURIComponent(`ollama:${job.model_name}`)}` }, icon('chat', 15), t('ft.imChatAusprobieren'))),
        job.rebuilding ? h('p', { class: 'ft-note-line ft-rebuild' }, h('span', { class: 'spinner' }), t('fttech.rebuilding', { step: phaseLabel(job) })) : null,
        r.rebuild_error ? h('p', { class: 'ft-note-line ft-fallback' }, icon('alert', 13), t('fttech.rebuildFailed', { error: r.rebuild_error })) : null,
        r.gguf?.imatrix ? h('p', { class: 'ft-note-line ft-imatrix' }, icon('info', 13), t('fttech.imatrixHelp', { full: fileSize(r.gguf.full_bytes), size: fileSize(r.gguf.bytes) })) : null,
        r.gguf && r.gguf.quant !== 'q8_0' && !r.gguf.imatrix && r.gguf.imatrix_note ? h('p', { class: 'ft-note-line ft-imatrix' }, icon('info', 13), t('fttech.noImatrix', { reason: r.gguf.imatrix_note })) : null,
        r.deploy_fallback ? h('p', { class: 'ft-note-line ft-fallback' }, icon('info', 13), r.deploy_fallback) : null,
        probeLine(r),
        copiesLine());
    }
    return h('section', { class: 'ft-deploy glass' }, h('span', { class: 'ft-deploy-icon warn' }, icon('alert', 22)),
      h('div', {}, h('strong', {}, t('ft.trainiertAberNochNicht')), h('p', {}, r.deploy_error || t('ft.ollamaWarNichtErreichbar'))),
      h('button', {
        class: 'btn primary', type: 'button',
        onClick: async () => { try { job = await post(`/finetune/jobs/${id}/deploy`); draw(); toast(t('ft.bereitgestellt')); } catch (error) { toast(error.message, 'error'); } },
      }, icon('upload', 15), t('ft.jetztBereitstellen')));
  }

  draw();
  poll(async () => {
    if (judgeActive(job.judge)) job.judge = (await get(`/finetune/jobs/${id}/judge/run`)).run;
    else if (['wartet', 'laeuft'].includes(job.status) || job.rebuilding) job = await get(`/finetune/jobs/${id}`);
    else return;
    whenDropdownsClosed(draw);
  }, 2000);
}

// --- Varianten vergleichen ------------------------------------------------------------------------
const SERIES = ['var(--series-1)', 'var(--series-3)', 'var(--series-2)', 'var(--series-7)', 'var(--series-5)', 'var(--series-4)'];

function multiChart(jobs) {
  const series = jobs.map((j) => j.val.length > 1 ? j.val : j.train).filter((pts) => pts.length > 1);
  if (!series.length) return h('div', { class: 'ft-chart empty', style: { height: '220px' } }, t('ft.dieKurvenErscheinenSobald'));
  const all = series.flat();
  const W = 640; const H = 220; const pad = 34;
  const xMax = Math.max(...all.map((p) => p[0])) || 1;
  const yMin = Math.min(...all.map((p) => p[1])); const yMax = Math.max(...all.map((p) => p[1]));
  const span = yMax - yMin || 1;
  const x = (v) => pad + (v / xMax) * (W - pad - 8);
  const y = (v) => 8 + (1 - (v - yMin) / span) * (H - 34);
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`); svg.setAttribute('preserveAspectRatio', 'none'); svg.setAttribute('role', 'img');
  svg.setAttribute('aria-label', t('ft.pruefverlustAllerVarianten'));
  const add = (tag, attrs) => { const el = document.createElementNS(ns, tag); for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v); svg.append(el); return el; };
  for (let i = 0; i <= 3; i += 1) {
    const v = yMin + (span * i) / 3;
    add('line', { x1: pad, x2: W - 8, y1: y(v), y2: y(v), class: 'grid' });
    add('text', { x: pad - 6, y: y(v) + 4, class: 'tick', 'text-anchor': 'end' }).textContent = v.toFixed(2);
  }
  add('text', { x: W - 8, y: H - 2, class: 'tick', 'text-anchor': 'end' }).textContent = t('ft.schritt', { xMax });
  jobs.forEach((j, i) => {
    const pts = j.val.length > 1 ? j.val : j.train;
    if (pts.length < 2) return;
    add('path', { d: pts.map((p, k) => `${k ? 'L' : 'M'}${x(p[0]).toFixed(1)},${y(p[1]).toFixed(1)}`).join(' '), class: 'series', style: `stroke: ${SERIES[i % SERIES.length]}` });
  });
  return h('div', { class: 'ft-chart', style: { height: `${H}px` } }, svg);
}

async function compareView(page, group, query, poll) {
  const ids = query.get('ids') || '';
  const url = group ? `/finetune/compare?group=${group}` : `/finetune/compare?ids=${ids}`;
  let data = await get(url);
  const body = h('div', { class: 'ft-body' });
  page.append(back('#/feintuning', t('ft.feintuning')), body);
  function draw() {
    const jobs = data.jobs;
    const running = jobs.filter((j) => ['wartet', 'laeuft'].includes(j.status)).length;
    const max = Math.max(100, ...jobs.map((j) => j.score_after || 0));
    clear(body,
      head(t('ft.variantenImVergleich'), running ? t('ft.vonFertigDieUebrigen', { v1: jobs.length - running, jobsCount: jobs.length }) : new Set(jobs.map((j) => j.dataset_id)).size > 1 ? t('merge.compareMixed') : t('ft.alleLaeufeFertigGleicher'),
        jobs.filter((j) => j.deployed && j.model).length > 1 ? h('a', { class: 'btn', href: `#/feintuning/arena?modelle=${encodeURIComponent(jobs.filter((j) => j.deployed && j.model).map((j) => j.model).join(','))}` }, icon('scale', 15), t('arena.blindTest')) : null,
        mergePartners(jobs.map((j) => ({ ...j, params: { method: j.lora ? 'lora' : '' }, dataset_id: j.dataset_id }))).length > 1 ? mergeLink(jobs.filter((j) => j.status === 'fertig' && j.lora).map((j) => j.id), 'btn') : null),
      h('div', { class: 'ft-variants' }, jobs.map((j, i) => h('a', { class: `ft-variant glass ${data.best === j.id ? 'best' : ''}`, href: `#/feintuning/training/${j.id}` },
        h('div', { class: 'ft-job-top' }, h('i', { class: 'ft-swatch', style: { background: SERIES[i % SERIES.length] } }), statusBadge({ status: j.status, status_label: statusLabel(j) }),
          data.best === j.id ? h('span', { class: 'ft-rec' }, t('ft.besterLauf')) : null),
        h('strong', {}, j.variant),
        h('span', { class: 'ft-job-sub' }, t('ft.rang2', { base: j.base, method: j.method, preset: j.preset, rank: j.rank })),
        h('div', { class: 'ft-variant-score' },
          j.score_after != null ? [h('span', {}, h('small', {}, 'vorher'), h('b', { class: scoreClass(j.score_before) }, j.score_before)), icon('chevron', 14),
            h('span', {}, h('small', {}, 'nachher'), h('b', { class: scoreClass(j.score_after) }, j.score_after))] : h('span', { class: 'muted' }, j.status === 'laeuft' ? t('ft.trainiert3') : t('ft.wartet2'))),
        h('div', { class: 'ft-eval-bar slim' }, h('div', {}, h('i', { class: 'after', style: { width: `${((j.score_after || 0) / max) * 100}%` } }))),
        h('dl', { class: 'ft-dl' }, h('dt', {}, t('ft.pruefverlust')), h('dd', {}, j.val_loss != null ? j.val_loss.toFixed(3) : '–'),
          h('dt', {}, t('ft.dauer')), h('dd', {}, j.seconds ? minutes(j.seconds) : '–'),
          j.tools_after != null ? [h('dt', {}, t('tests.werkzeuge')), h('dd', {}, `${j.tools_before} → ${j.tools_after}`)] : null,
          j.judge_after != null ? [h('dt', {}, t('judge.short')), h('dd', {}, `${j.judge_before} → ${j.judge_after}`)] : null,
          h('dt', {}, t('ft.bereitgestellt2')), h('dd', {}, j.deployed ? 'ja' : 'nein'))))),
      h('section', { class: 'ft-live-chart glass' }, h('div', { class: 'ft-chart-head' }, h('h3', {}, t('ft.pruefverlustJeVariante')),
        jobs.map((j, i) => h('span', { class: 'ft-legend' }, h('i', { style: { background: SERIES[i % SERIES.length] } }), j.variant.split(' – ').at(-1)))),
      multiChart(jobs), h('p', { class: 'field-help' }, t('ft.niedrigerIstBesserLaeuft'))));
  }
  draw();
  poll(async () => { if (data.jobs.some((j) => ['wartet', 'laeuft'].includes(j.status))) { data = await get(url); whenDropdownsClosed(draw); } }, 2500);
}

// --- Autopilot (seit 0.55) ------------------------------------------------------------------------
function autopilotSection(meta) {
  const runs = meta.autopilot || [];
  const ready = meta.datasets.filter((d) => d.approved >= 10);
  return h('section', { class: 'ft-section ft-ap-section' },
    h('div', { class: 'ft-ap-hero glass' },
      h('div', { class: 'ft-ap-hero-text' },
        h('span', { class: 'ft-eyebrow' }, icon('spark', 13), t('ft.autopilot2')),
        h('h2', {}, t('ft.dasBesteModellAus')),
        h('p', {}, t('ft.gisPrueftDieDaten'))),
      h('a', { class: `btn primary ${ready.length ? '' : 'disabled'}`, href: '#/feintuning/autopilot/neu' }, icon('play', 15), t('ft.autopilotStarten'))),
    runs.length ? h('div', { class: 'ft-ap-runs' }, runs.map(autopilotCard)) : null);
}

function autopilotCard(run) {
  const active = run.jobs.find((j) => ['laeuft', 'wartet'].includes(j.status));
  const best = run.jobs.find((j) => j.best);
  return h('a', { class: `ft-ap-card glass ${run.status}`, href: `#/feintuning/autopilot/${run.id}` },
    h('div', { class: 'ft-job-top' }, h('span', { class: `badge ft-status ${STATUS_CLASS[run.status] || ''}` }, run.status === 'laeuft' ? h('span', { class: 'spinner' }) : null, statusLabel(run)), h('time', {}, relTime(run.finished_at || run.updated_at))),
    h('strong', {}, run.name),
    h('span', { class: 'ft-job-sub' }, [run.base_label || t('ft.basismodellWaehltGis'), run.goal_label].filter(Boolean).join(' · ')),
    h('ol', { class: 'ft-ap-mini' }, run.timeline.map((item) => h('li', { class: `${item.state} ${item.skipped ? 'skipped' : ''}`, title: item.label }))),
    h('span', { class: 'ft-job-foot' }, run.status === 'laeuft' ? `${run.stage_label}${active ? ` · ${active.percent.toFixed(0)} %` : ''}` : run.status === 'fertig' ? [icon('check', 13), ` ${run.model_name}`] : run.error || statusLabel(run)),
    best?.score != null ? h('span', { class: 'ft-job-score' }, run.baseline != null ? [h('b', { class: scoreClass(run.baseline) }, run.baseline), icon('chevron', 11)] : null, h('b', { class: scoreClass(best.score) }, Math.round(best.score)), t('ft.punkte')) : null);
}

async function autopilotSetup(page, query) {
  const meta = await get('/finetune/meta');
  const usable = meta.datasets.filter((d) => d.approved >= 10);
  const state = { dataset: query.get('daten') || usable[0]?.id || '', model: '', goal: 'ausgewogen', minutes: 0, preference: true, search: true };
  page.append(back(state.dataset ? `#/feintuning/daten/${state.dataset}` : '#/feintuning', t('ft.zurueck')),
    head(t('ft.autopilotStarten'), t('ft.gisTrainiertVonSelbst2')));
  if (!usable.length) {
    page.append(h('div', { class: 'empty glass' }, icon('table', 28), h('h2', {}, t('ft.nochKeinDatensatzBereit')), h('p', {}, t('ft.derAutopilotBrauchtMindestens')),
      h('a', { class: 'btn primary', href: '#/feintuning/neu' }, t('ft.datensatzAnlegen'))));
    return;
  }
  const form = h('div');
  const steps = [
    ['table', t('ft.datenPruefen'), t('ft.aufbereitenDoppeltesLoeschenGeheimnisse')],
    ['layers', t('ft.basismodellWaehlen'), t('ft.schonHeruntergeladeneZuerstMit')],
    ['shuffle', t('ft.einstellungenSuchen'), t('search.step')],
    ['play', t('ft.haupttraining'), t('search.mainStep')],
    ['retry', t('ft.schwaechenNachtrainieren'), t('ft.testfragenDieNochDanebengehen')],
    ['spark', t('ft.praeferenztraining'), t('ft.eigeneFehlerDesModells')],
    ['check', t('ft.bestesModellBereitstellen'), t('ft.nurDerBesteStand')],
  ];
  function draw() {
    const select = h('select', { onChange: () => { state.dataset = select.value; } }, usable.map((d) => h('option', { value: d.id, selected: d.id === state.dataset }, t('ft.beispiele4', { name: d.name, approved: num(d.approved), v3: d.tests ? t('ft.testfragen2', { tests: d.tests }) : '' }))));
    const models = h('select', { onChange: () => { state.model = models.value; } },
      h('option', { value: '' }, t('ft.gisWaehlt', { v1: meta.recommended ? ` (z. B. ${meta.models.find((m) => m.key === meta.recommended)?.label})` : '' })),
      meta.models.filter((m) => !m.images && m.fit.level !== 'zu_gross').map((m) => h('option', { value: m.key, selected: m.key === state.model }, `${m.label}${m.installed ? t('ft.schonGeladen') : ''}`)));
    const seg = (key, options) => h('div', { class: 'segmented', role: 'tablist' }, options.map(([v, l]) => h('button', { type: 'button', class: state[key] === v ? 'active' : '', onClick: () => { state[key] = v; draw(); } }, l)));
    const flag = (key, label, help) => {
      const box = h('input', { type: 'checkbox', checked: state[key], onChange: (e) => { state[key] = e.target.checked; draw(); } });
      return h('label', { class: 'field switch-field' }, h('div', {}, h('strong', {}, label), h('span', { class: 'field-help' }, help)), h('span', { class: 'switch' }, box, h('i')));
    };
    clear(form, h('div', { class: 'ft-setup' },
      h('div', { class: 'ft-setup-main' },
        h('section', { class: 'panel glass' }, h('div', { class: 'form-grid' },
          h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('ft.datensatz')), select),
          h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('ft.basismodell')), models))),
        h('h2', { class: 'section-title' }, icon('settings', 18), t('ft.ziel')),
        seg('goal', [['ausgewogen', t('ft.ausgewogen')], ['gruendlich', t('ft.gruendlich')], ['intensiv', t('ft.maximal')]]),
        h('p', { class: 'field-help' }, { ausgewogen: t('ft.empfohlenGuteErgebnisseIn'), gruendlich: t('ft.mehrSchritteUndHoeherer'), intensiv: t('ft.allesWasGehtHoher') }[state.goal]),
        h('h2', { class: 'section-title' }, icon('clock', 18), t('ft.zeitlimit')),
        seg('minutes', [[0, t('ft.ohne')], [60, t('ft.1Std')], [120, t('ft.2Std')], [240, t('ft.4Std')], [480, t('ft.ueberNacht')]]),
        h('p', { class: 'field-help' }, t('ft.mitZeitlimitTeiltGis')),
        h('section', { class: 'panel glass' }, flag('search', t('ft.einstellungenSuchen'), t('search.help')),
          flag('preference', t('ft.praeferenztrainingAmEnde'), t('ft.schaerftZahlenFristenUnd')))),
      h('aside', { class: 'ft-summary glass ft-ap-plan' },
        h('h3', {}, icon('spark', 16), t('ft.soGehtDerAutopilot')),
        h('ol', { class: 'ft-ap-steps' }, steps.map(([ic, title, text], i) => h('li', { class: (i === 2 && !state.search) || (i === 5 && !state.preference) ? 'off' : '' },
          h('i', {}, icon(ic, 14)), h('div', {}, h('strong', {}, title), h('span', {}, text))))),
        h('button', {
          class: 'btn primary block', type: 'button',
          onClick: async (e) => {
            e.target.disabled = true;
            try {
              const run = await post('/finetune/autopilot', { dataset_id: state.dataset, base_model: state.model, goal: state.goal, minutes: state.minutes, preference: state.preference, search: state.search });
              navigate(`#/feintuning/autopilot/${run.id}`);
            } catch (error) { toast(error.message, 'error'); e.target.disabled = false; }
          },
        }, icon('play', 15), t('ft.autopilotStarten')),
        h('p', { class: 'field-help' }, t('ft.macBzwPCSind')))));
  }
  page.append(form);
  draw();
}

async function autopilotView(page, id, poll) {
  let run = await get(`/finetune/autopilot/${id}`);
  const body = h('div', { class: 'ft-body' });
  page.append(back('#/feintuning', t('ft.feintuning')), body);
  const time = (item) => new Date(item * 1000).toLocaleTimeString(locale(), { hour: '2-digit', minute: '2-digit' });
  function draw() {
    const best = run.jobs.find((j) => j.best);
    const active = run.jobs.find((j) => ['laeuft', 'wartet'].includes(j.status));
    const actions = [];
    if (run.status === 'laeuft') {
      actions.push(h('button', {
        class: 'btn danger', type: 'button',
        onClick: async () => { if (await confirmDialog(t('ft.autopilotAbbrechen'), t('ft.laufendeTrainingsDesAutopiloten'), t('common.cancel'))) { run = await post(`/finetune/autopilot/${id}/stop`); draw(); } },
      }, icon('stop', 15), t('common.cancel')));
    } else {
      if (run.status === 'fertig' && run.model_name) actions.push(h('a', { class: 'btn', href: `#/feintuning/arena?modelle=${encodeURIComponent(run.model_name)}&daten=${encodeURIComponent(run.dataset_id || '')}` }, icon('scale', 15), t('arena.blindTest')));
      actions.push(h('button', {
        class: 'icon-btn', type: 'button', title: t('ft.laufLoeschenDieTrainings'),
        onClick: async () => { if (await confirmDialog(t('ft.autopilotLaufLoeschen'), t('ft.dasProtokollWirdGeloescht'))) { await del(`/finetune/autopilot/${id}`); navigate('#/feintuning'); } },
      }, icon('trash', 16)));
    }
    const statusBadgeAp = h('span', { class: `badge ft-status ${STATUS_CLASS[run.status] || ''}` }, run.status === 'laeuft' ? h('span', { class: 'spinner' }) : null, statusLabel(run));
    clear(body,
      head(t('ft.autopilot3', { name: run.name }), [run.base_label || t('ft.basismodellWaehltGis'), t('ft.ziel2', { goal_label: run.goal_label }), run.minutes ? t('ft.zeitlimit2', { minutes: minutes(run.minutes * 60) }) : '', t('ft.startedWhen', { when: relTime(run.created_at) })].filter(Boolean).join(' · '), statusBadgeAp, ...actions),
      run.error ? h('div', { class: 'callout warn' }, icon('alert', 16), h('span', {}, run.error)) : null,
      h('div', { class: 'ft-ap-top' },
        h('section', { class: 'ft-live-ring glass' }, ring(run.percent, run.status === 'fertig' ? t('ft.doneState') : run.stage_label),
          h('div', { class: 'ft-live-facts' },
            h('div', {}, h('span', {}, t('ft.basismodellVorher')), h('strong', {}, run.baseline != null ? t('ft.punkte3', { baseline: run.baseline }) : '–')),
            h('div', {}, h('span', {}, t('ft.bisherBestes')), h('strong', { class: best?.score != null ? scoreClass(best.score) : '' }, best?.score != null ? t('ft.punkte4', { score: Math.round(best.score) }) : best ? t('ft.ohneTestfragen') : '–')),
            h('div', {}, h('span', {}, t('ft.lernrate')), h('strong', {}, run.lr ? run.lr.toExponential(1).replace('.0e', 'e').replace('.', locale().startsWith('de') ? ',' : '.') : '–')),
            h('div', {}, h('span', {}, t('ft.trainings')), h('strong', {}, `${run.jobs.filter((j) => j.status === 'fertig').length} / ${run.jobs.length}`)))),
        h('section', { class: 'ft-ap-timeline glass' }, h('h3', {}, t('ft.stufen')),
          h('ol', {}, run.timeline.map((task) => h('li', { class: `${task.state} ${task.skipped ? 'skipped' : ''}` },
            h('i', {}, task.state === 'aktiv' ? h('span', { class: 'spinner' }) : AP_STATE_ICON[task.state] ? icon(task.skipped ? 'chevron' : AP_STATE_ICON[task.state], 12) : ''),
            h('div', {}, h('strong', {}, task.label), task.skipped ? h('span', {}, t('ft.uebersprungen4', { note: task.note }))
              : task.state === 'aktiv' && active && active.stage === task.key ? h('span', {}, `${active.name.split(' – ').pop()}: ${phaseLabel(active) || statusLabel(active)}${active.status === 'laeuft' ? ` · ${active.percent.toFixed(0)} %` : ''}${active.device_name ? ` · ${active.device_name}` : ''}`) : null)))))),
      searchPanel(run.search),
      run.jobs.length ? h('section', { class: 'ft-section' }, h('h2', { class: 'section-title' }, icon('pulse', 18), t('ft.trainingsDesAutopiloten'), h('small', {}, t('ft.probelaeufeKommenNichtIn'))),
        h('div', { class: 'ft-ap-jobs' }, run.jobs.filter((j) => !(run.search && j.stage === 'suche')).map((j) => h('a', { class: `ft-ap-job glass ${j.best ? 'best' : ''} ${j.status}`, href: `#/feintuning/training/${j.id}` },
          h('span', { class: 'ft-ap-stage' }, { suche: t('ft.suche'), haupt: t('ft.haupttraining'), schwach: t('ft.schwaechen'), praeferenz: t('ft.praeferenzen') }[j.stage] || j.stage),
          h('strong', {}, j.variant || j.name.split(' – ').pop()),
          h('span', { class: 'ft-job-sub' }, [PREFERENCE[j.objective] ? PREFERENCE[j.objective] : t('ft.lernrate2', { toExponential: Number(j.learning_rate).toExponential(0) }), j.device_name].filter(Boolean).join(' · ')),
          j.status === 'laeuft' ? h('div', { class: 'ft-progress' }, h('i', { style: { width: `${j.percent}%` } })) : null,
          h('span', { class: 'ft-ap-score' }, j.score != null ? h('b', { class: scoreClass(j.score) }, Math.round(j.score)) : j.status === 'fertig' && j.loss != null ? h('b', {}, j.loss.toFixed(3)) : h('em', {}, statusLabel(j)),
            j.score != null ? t('ft.punkte') : j.status === 'fertig' && j.loss != null ? t('ft.pruefverlust2') : ''),
          j.best ? h('span', { class: 'ft-ap-best' }, icon('star', 12), t('ft.besterStand4')) : null)))) : null,
      h('section', { class: 'ft-section' }, h('h2', { class: 'section-title' }, icon('notes', 18), t('ft.entscheidungen'), h('small', {}, t('ft.warumGisWasGetan'))),
        h('ol', { class: 'ft-ap-log glass' }, [...run.log].reverse().map((e) => h('li', { class: e.kind },
          h('time', {}, time(e.at)), h('i', {}, icon(LOG_ICON[e.kind] || 'info', 13)), h('p', {}, e.text))))));
  }
  draw();
  poll(async () => { if (run.status === 'laeuft') { run = await get(`/finetune/autopilot/${id}`); whenDropdownsClosed(draw); } }, 2500);
}
