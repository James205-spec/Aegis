// Hardware-Check (2026-12-15): scans this computer and shows which local AI models fit and how fast they would
// answer. Data: /api/lokal (hardware per computer, catalog, fit per model), scan: POST /api/lokal/scan,
// download through Ollama: POST /api/lokal/download.
// i18n: all texts from the catalog
import { get, post } from '../api.js';
import { clear, confirmDialog, h, icon, toast, whenDropdownsClosed } from '../ui.js';
import { lazy, locale, t } from '../i18n.js';
import { localizeNodes } from './lokal.js';

if (!document.getElementById('lokal-css')) {
  document.head.append(h('link', { id: 'lokal-css', rel: 'stylesheet', href: '/static/css/lokal.css' }));
}

const GROUPS = lazy(() => [
  [t('lokalhw.fluessig'), 'r-fast', t('lokalhw.laeuftFluessig'), t('lokalhw.ab25WoerterS')],
  ['gut', 'r-good', t('lokalhw.laeuftGut'), t('lokalhw.10Bis25Woerter')],
  ['langsam', 'r-slow', t('lokalhw.laeuftLangsam'), t('lokalhw.4Bis10Woerter')],
  [t('lokalhw.zaeh'), 'r-crawl', t('lokalhw.laeuftZaeh'), t('lokalhw.unter4WoerterS')],
  [t('lokalhw.passtNicht'), 'r-no', t('lokalhw.passtNicht2'), t('lokalhw.zuWenigSpeicherAuf')],
]);
const PLACE = lazy(() => ({ grafik: t('lokalhw.aufDerGrafik'), teilweise: t('lokalhw.teilsAufDemProzessor'), prozessor: t('lokalhw.aufDemProzessor') }));
const STEPS = lazy(() => [['cpu', t('lokalhw.prozessor')], ['memory', t('lokalhw.arbeitsspeicher')], ['monitor', t('lokalhw.grafikkarteUndGrafikspeicher')],
  ['bolt', t('lokalhw.speicherbandbreite')], ['folder', t('lokalhw.freierSpeicherplatz')], ['server', t('lokalhw.ollama')]]);
const FILTERS = lazy(() => [['tools', t('lokalhw.mitWerkzeugen')], ['vision', t('lokalhw.verstehtBilder')], ['thinking', t('lokalhw.denktNach')], ['de', t('lokalhw.gutesDeutsch')]]);
const num = (value, digits = 0) => Number(value || 0).toLocaleString(locale(), { maximumFractionDigits: digits, minimumFractionDigits: digits });
const stars = (n) => '★'.repeat(n) + '☆'.repeat(3 - n);
const ANSWER_WORDS = 200;

export function usableMemory(hw) {
  if (!hw?.ram_gb) return 0;
  if (hw.apple_silicon || hw.vram_gb) return hw.vram_gb || 0;
  return Math.max(0, hw.ram_gb - (String(hw.board || '').startsWith('Raspberry') ? 1.5 : 3));
}

export async function renderHardwareCheck(main) {
  const page = h('div', { class: 'page wide lokal hw-page' });
  clear(main, page);
  const view = { data: localizeNodes(await get('/lokal')), node: 'hier', filters: new Set(), scanning: false, scanStep: -1, showNo: false };
  let timer = 0;

  async function refresh(fresh = false) {
    try { view.data = localizeNodes(await get(`/lokal${fresh ? '?frisch=1' : ''}`)); } catch { return; }
    if (page.isConnected) draw();
  }
  function schedule() {
    clearTimeout(timer);
    if (!view.data.downloads.some((d) => d.status === 'laedt')) return;
    timer = setTimeout(() => whenDropdownsClosed(() => { if (page.isConnected) refresh(); }), 1500);
  }

  function draw() {
    const node = currentNode();
    clear(page,
      h('div', { class: 'page-head' },
        h('div', {},
          h('a', { class: 'back', href: '#/labor' }, icon('chevron', 14), t('lokalhw.labor')),
          h('h1', {}, t('lokalhw.hardwareCheck')),
          h('p', { class: 'muted' }, t('lokalhw.gisScanntDenRechner')))),
      nodePicker(),
      scanPanel(node),
      node.hardware?.ram_gb ? [verdict(node), modelList(node)] : null);
    schedule();
  }

  function currentNode() {
    const d = view.data;
    return d.nodes.find((n) => n.id === view.node) || d.nodes[0];
  }

  function nodePicker() {
    const nodes = view.data.nodes.filter((n) => n.kind === 'hier' || n.hardware?.ram_gb);
    if (nodes.length < 2) return null;
    return h('div', { class: 'segmented hw-nodes', role: 'tablist', 'aria-label': t('lokalhw.rechner') },
      nodes.map((n) => h('button', { type: 'button', role: 'tab', class: view.node === n.id ? 'active' : '', onClick: () => { view.node = n.id; draw(); } },
        icon(n.kind === 'rechner' ? 'server' : 'monitor', 14), n.name)));
  }

  // --- Scan ---------------------------------------------------------------------------------------------------
  async function scan() {
    if (view.scanning) return;
    view.scanning = true;
    view.scanStep = 0;
    draw();
    const request = post('/lokal/scan').then(() => get('/lokal?frisch=1'));
    for (let step = 1; step <= STEPS.length; step += 1) {
      await new Promise((resolve) => { setTimeout(resolve, 260); });
      view.scanStep = step;
      if (page.isConnected) draw();
    }
    try {
      view.data = localizeNodes(await request);
      toast(t('lokalhw.hardwareGescannt'), 'ok');
    } catch (error) { toast(error.message, 'error'); }
    view.scanning = false;
    view.scanStep = -1;
    if (page.isConnected) draw();
  }

  function scanPanel(node) {
    const hw = node.hardware || {};
    const here = node.id === 'hier';
    const gpu = (hw.gpus || []).find((g) => g.vendor !== 'apple') || null;
    const memory = usableMemory(hw);
    const tiles = hw.ram_gb ? [
      tile('cpu', t('lokalhw.prozessor'), hw.apple_silicon ? t('lokalhw.apple', { chip: hw.chip }) : (hw.chip || hw.cpu || t('lokalhw.unbekannt')), hw.cores ? t('lokalhw.kerne', { cores: hw.cores, v2: hw.gpu_cores ? t('lokalhw.gpuKerne', { gpu_cores: hw.gpu_cores }) : '' }) : ''),
      tile('memory', t('lokalhw.arbeitsspeicher'), `${num(hw.ram_gb)} GB`, hw.unified_memory ? t('lokalhw.gemeinsamFuerProzessorUnd') : ''),
      tile('monitor', t('lokalhw.grafik'), gpu ? gpu.name : hw.apple_silicon ? t('lokalhw.imChipMetal') : t('lokalhw.keineGrafikkarte'),
        gpu ? t('lokalhw.gbGrafikspeicher', { vram_gb: num(gpu.vram_gb) }) : hw.apple_silicon ? t('lokalhw.bisGBFuerModelle', { vram_gb: num(hw.vram_gb, 1) }) : t('lokalhw.modelleLaufenAufDem')),
      tile('bolt', t('lokalhw.speicherbandbreite'), t('lokalhw.gbS', { v1: num(hw.gpu_bandwidth_gbs || hw.bandwidth_gbs) }), t('lokalhw.bestimmtDasTempoBeim')),
      tile('folder', t('lokalhw.freierSpeicherplatz'), hw.disk_free_gb ? `${num(hw.disk_free_gb)} GB` : '–', t('lokalhw.fuerDieModelldateien')),
      tile('server', t('lokalhw.ollama'), node.online ? t('lokalhw.laeuft', { ollama: node.ollama }) : t('lokalhw.nichtGefunden'), node.online ? t('lokalhw.modelleGeladen', { v1: node.models?.length || 0 }) : t('lokalhw.modellordnerOllamaInstallieren'), node.online ? 'ok' : 'warn'),
    ] : [];
    const steps = view.scanning ? h('ol', { class: 'hw-steps', 'aria-live': 'polite' }, STEPS.map(([ic, label], index) => h('li', { class: index < view.scanStep ? 'done' : index === view.scanStep ? 'now' : '' },
      h('span', { class: 'hw-step-ico' }, icon(index < view.scanStep ? 'check' : ic, 14)), label))) : null;
    return h('section', { class: `hw-scan glass ${view.scanning ? 'scanning' : ''}` },
      h('div', { class: 'hw-scan-head' },
        h('span', { class: 'hw-radar' }, icon('cpu', 26)),
        h('div', { class: 'hw-scan-text' },
          h('strong', {}, node.name),
          h('span', { class: 'muted small' }, hw.summary || t('lokalhw.hardwareNochUnbekannt')),
          hw.scanned_at ? h('span', { class: 'muted small' }, t('lokalhw.gescannt', { v1: new Date(hw.scanned_at * 1000).toLocaleString(locale(), { dateStyle: 'short', timeStyle: 'short' }), v2: hw.source === 'manuell' ? t('lokalhw.vonHandEingetragen') : '' })) : null),
        here && view.data.admin ? h('button', { class: 'btn primary', type: 'button', disabled: view.scanning, onClick: scan }, icon('refresh', 15), view.scanning ? t('lokalhw.scannt') : t('lokalhw.jetztScannen')) : null),
      steps,
      tiles.length ? h('div', { class: 'hw-tiles' }, tiles) : h('p', { class: 'callout' }, icon('info', 16), here ? t('lokalhw.nochKeinScanJetzt') : t('lokalhw.dieHardwareDiesesRechners')),
      memory ? h('div', { class: 'lk-meter hw-meter', title: t('lokalhw.speicherDenEinModell') },
        h('span', {}, hw.apple_silicon ? t('lokalhw.fuerModelleNutzbarGrafik') : hw.vram_gb ? t('lokalhw.grafikspeicherFuerModelle') : t('lokalhw.arbeitsspeicherFuerModelle')),
        h('b', {}, `${num(memory, memory % 1 ? 1 : 0)} GB`),
        h('i', {}, h('em', { style: { width: `${Math.min(100, (memory / 128) * 100)}%` } }))) : null);
  }

  function tile(ic, label, value, sub, kind = '') {
    return h('div', { class: `hw-tile ${kind}` },
      h('span', { class: 'hw-tile-ico' }, icon(ic, 17)),
      h('span', { class: 'hw-tile-label small muted' }, label),
      h('strong', { class: 'hw-tile-value' }, value),
      sub ? h('span', { class: 'hw-tile-sub small muted' }, sub) : null);
  }

  // --- Result ---------------------------------------------------------------------------------------------------
  function measured(node, tag) {
    const info = view.data.installed.find((m) => m.name === tag);
    return info?.speed?.[node.id]?.tokens_per_second || 0;
  }

  function verdict(node) {
    const d = view.data;
    const fit = d.fit[node.id] || {};
    const best = d.catalog.find((m) => m.tag === d.recommended[node.id]);
    const counts = Object.fromEntries(GROUPS.map(([key]) => [key, 0]));
    for (const m of d.catalog) counts[fit[m.tag]?.rating || t('lokalhw.passtNicht')] += 1;
    const v = best ? fit[best.tag] : null;
    return h('section', { class: 'hw-verdict glass' },
      best ? h('div', { class: 'hw-best' },
        h('span', { class: 'hw-best-ico' }, icon('star', 20)),
        h('div', {},
          h('span', { class: 'lk-kicker' }, t('lokalhw.empfehlungFuerDiesenRechner')),
          h('strong', {}, best.name, ' ', h('code', {}, best.tag)),
          h('span', { class: 'muted small' }, t('lokalhw.woerterSEineAntwort', { speed_tps: num(v.speed_tps), v2: PLACE[v.place] || '', ANSWER_WORDS, answerTime: answerTime(v.speed_tps) }))))
        : h('p', { class: 'muted' }, t('lokalhw.fuerDiesenRechnerPasst')),
      h('div', { class: 'hw-counts' }, GROUPS.map(([key, cls, label]) => h('span', { class: `hw-count ${cls}` }, h('b', {}, counts[key]), label))));
  }

  function answerTime(tps) {
    const seconds = ANSWER_WORDS / Math.max(tps, 0.1);
    return seconds < 90 ? `${num(seconds, seconds < 10 ? 1 : 0)} s` : `${num(seconds / 60, 1)} min`;
  }

  function modelList(node) {
    const d = view.data;
    const fit = d.fit[node.id] || {};
    const f = view.filters;
    let models = d.catalog.slice();
    if (f.has('tools')) models = models.filter((m) => m.tools);
    if (f.has('vision')) models = models.filter((m) => m.vision);
    if (f.has('thinking')) models = models.filter((m) => m.thinking);
    if (f.has('de')) models = models.filter((m) => m.german >= 3);
    const max = Math.max(30, ...models.map((m) => fit[m.tag]?.speed_tps || 0));
    return h('section', { class: 'hw-models' },
      h('div', { class: 'lk-catalog-head' },
        h('h3', { class: 'section-title' }, icon('spark', 17), t('lokalhw.welcheModellePassen')),
        h('div', { class: 'filter-chips' }, FILTERS.map(([id, label]) => h('button', {
          type: 'button', class: `filter-chip ${f.has(id) ? 'on' : ''}`, onClick: () => { if (f.has(id)) f.delete(id); else f.add(id); draw(); },
        }, label)))),
      h('p', { class: 'small muted' }, t('lokalhw.geschaetztAusSpeicherUnd')),
      GROUPS.map(([key, cls, label, hint]) => {
        const list = models.filter((m) => (fit[m.tag]?.rating || t('lokalhw.passtNicht')) === key)
          .sort((a, b) => (fit[b.tag]?.speed_tps || 0) - (fit[a.tag]?.speed_tps || 0) || b.quality - a.quality);
        if (!list.length) return null;
        const rows = list.map((m) => row(node, m, fit[m.tag], max));
        if (key === 'passt n\u0069cht') { // server rating key
          return h('details', { class: 'hw-group hw-nofit', open: view.showNo, onToggle: (event) => { view.showNo = event.target.open; } },
            h('summary', {}, h('span', { class: `lk-rating ${cls}` }, label), h('span', { class: 'small muted' }, t('lokalhw.modelle', { listCount: list.length, hint }))),
            h('div', { class: 'hw-rows' }, rows));
        }
        return h('div', { class: 'hw-group' },
          h('div', { class: 'hw-group-head' }, h('span', { class: `lk-rating ${cls}` }, label), h('span', { class: 'small muted' }, hint)),
          h('div', { class: 'hw-rows' }, rows));
      }));
  }

  function row(node, m, v, max) {
    const d = view.data;
    const installed = d.installed.some((x) => x.name === m.tag && x.nodes.some((n) => n.id === node.id));
    const dl = d.downloads.find((x) => x.node === node.id && x.model === m.tag && x.status === 'laedt');
    const pct = dl?.total ? Math.round((dl.completed / dl.total) * 100) : 0;
    const real = measured(node, m.tag);
    const tps = real || v?.speed_tps || 0;
    const cls = GROUPS.find(([key]) => key === (v?.rating || t('lokalhw.passtNicht')))[1];
    const memory = usableMemory(node.hardware);
    return h('article', { class: `hw-row glass ${m.tag === d.recommended[node.id] ? 'recommended' : ''}` },
      h('div', { class: 'hw-row-name' },
        h('strong', {}, m.name, m.tag === d.recommended[node.id] ? h('span', { class: 'hw-star', title: t('lokalhw.empfehlung') }, icon('star', 12)) : null),
        h('span', { class: 'small muted' }, t('lokalhw.mrdParameter', { maker: m.maker, params_b: num(m.params_b, m.params_b < 10 ? 1 : 0), v3: m.moe ? t('lokal.activeParams', { n: num(m.active_b, 1) }) : '' }), h('code', {}, m.tag)),
        h('span', { class: 'hw-caps small' },
          m.tools ? h('span', { class: 'lk-cap' }, icon('tool', 11), t('lokalhw.werkzeuge')) : null,
          m.vision ? h('span', { class: 'lk-cap' }, icon('image', 11), t('lokalhw.bilder')) : null,
          m.thinking ? h('span', { class: 'lk-cap' }, icon('memory', 11), t('lokalhw.denktNach')) : null,
          h('span', { class: 'lk-cap muted', title: t('lokalhw.deutsch') }, `DE ${stars(m.german)}`))),
      v?.fits ? h('div', { class: 'hw-row-speed' },
        h('div', { class: 'lk-speed-bar' }, h('i', { class: cls, style: { width: `${Math.max(4, Math.min(100, (tps / max) * 100))}%` } })),
        h('span', { class: 'small' }, h('b', {}, `≈ ${num(tps, tps < 10 ? 1 : 0)}`), t('lokalhw.woerterS', { v1: real ? t('lokalhw.measured') : PLACE[v.place] || '' })),
        h('span', { class: 'small muted' }, t('lokalhw.woerterIn', { ANSWER_WORDS, answerTime: answerTime(tps) })))
        : h('div', { class: 'hw-row-speed' }, h('span', { class: 'small muted' }, t('lokalhw.brauchtGBNutzbarSind', { need_gb: num(m.need_gb, 1), memory: num(memory, memory % 1 ? 1 : 0) }))),
      h('div', { class: 'hw-row-size small muted' }, h('span', {}, icon('download', 12), `${num(m.size_gb, 1)} GB`), h('span', {}, icon('cpu', 12), t('lokalhw.brauchtGB', { need_gb: num(m.need_gb, 1) }))),
      h('div', { class: 'hw-row-act' },
        installed ? h('span', { class: 'lk-have' }, icon('check', 14), t('lokalhw.installiert'))
          : dl ? h('div', { class: 'hw-dl' }, h('div', { class: 'lk-bar small-bar', title: `${pct} %` }, h('i', { style: { width: `${pct}%` } })), h('span', { class: 'small muted' }, `${pct} %`))
            : d.admin && node.online && v?.fits ? h('button', { class: 'btn small', type: 'button', onClick: () => download(node, m, v) }, icon('download', 14), t('lokalhw.ueberOllamaLaden')) : null),
      v?.warn ? h('p', { class: 'hw-row-warn small' }, icon('info', 12), v.warn) : null);
  }

  async function download(node, m, v) {
    if (v?.warn && !await confirmDialog(t('lokalhw.trotzdemLaden'), `${m.tag}: ${v.warn}`, t('lokalhw.laden'))) return;
    try {
      await post('/lokal/download', { node: node.id, model: m.tag });
      toast(t('lokalhw.ollamaLaedtGB', { tag: m.tag, size_gb: num(m.size_gb, 1) }), 'ok');
      await refresh(true);
    } catch (error) { toast(error.message, 'error'); }
  }

  draw();
  return () => clearTimeout(timer);
}
