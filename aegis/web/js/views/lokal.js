// Lokale KI: Hardware der eigenen Rechner, passende Modelle mit Tempo, Download/Löschen, Umschalten Standard ↔ Lokal.
// i18n: all texts from the catalog
import { get, post, put, del } from '../api.js';
import { state } from '../app.js';
import { fromServer, lazy, locale, t, tn } from '../i18n.js';
import { clear, confirmDialog, h, icon, modal, relTime, toast, whenDropdownsClosed } from '../ui.js';

if (!document.getElementById('lokal-css')) {
  document.head.append(h('link', { id: 'lokal-css', rel: 'stylesheet', href: '/static/css/lokal.css' }));
}

// The server names the computer Ægis runs on ("Dieser Mac", "Dieser PC" …); other names are the devices' own.
const HERE_NAMES = ['lokal.thisMac', 'lokal.thisPc', 'lokal.thisPi', 'lokal.thisComputer'];
export const nodeName = (name) => HERE_NAMES.reduce((text, key) => fromServer(key, text), name);
export function localizeNodes(data) {
  for (const node of data?.nodes || []) node.name = nodeName(node.name);
  if (data?.target?.name) data.target.name = nodeName(data.target.name);
  return data;
}

// The server's rating keys are German words.
const RATING = lazy(() => ({
  'fl\u00fcssig': { cls: 'r-fast', label: t('lokal.fluessig') },
  gut: { cls: 'r-good', label: t('lokal.gut') },
  langsam: { cls: 'r-slow', label: t('lokal.langsam') },
  'z\u00e4h': { cls: 'r-crawl', label: t('lokal.zaeh') },
  'passt n\u0069cht': { cls: 'r-no', label: t('lokal.passtNicht') },
}));
const PLACE = lazy(() => ({ grafik: t('lokal.aufDerGrafik'), teilweise: t('lokal.teilsAufDemProzessor'), prozessor: t('lokal.aufDemProzessor') }));
const SOURCE = lazy(() => ({ katalog: t('lokal.katalog'), feintuning: t('lokal.feintuning'), eigen: t('lokal.eigenes'), kopie: t('lokal.exemplar') }));
const NODE_ICON = { hier: 'monitor', geraet: 'monitor', rechner: 'server' };
const FILTERS = lazy(() => [['passt', t('lokal.passt')], ['tools', t('lokal.mitWerkzeugen')], ['vision', t('lokal.verstehtBilder')], ['mistral', t('lokal.mistral')], ['finetune', t('lokal.feintuningBasis')]]);
const gb = (bytes) => `${(bytes / 1024 ** 3).toFixed(1).replace('.', ',')} GB`;
const num = (value, digits = 0) => Number(value || 0).toLocaleString(locale(), { maximumFractionDigits: digits, minimumFractionDigits: digits });
const stars = (n) => '★'.repeat(n) + '☆'.repeat(3 - n);

export async function renderLokal(main, parts) {
  const page = h('div', { class: 'page wide lokal' });
  clear(main, page);
  const view = { data: localizeNodes(await get('/lokal')), tab: ['passt', 'einrichten'].includes(parts[0]) ? parts[0] : 'modelle', node: 'hier', filters: new Set(['passt']), busy: new Set(), matrix: null };
  view.node = view.data.target?.id || (view.data.nodes.find((n) => n.kind === 'geraet' && n.online) || view.data.nodes[0]).id;
  let timer = 0;

  async function refresh(fresh = false) {
    try { view.data = localizeNodes(await get(`/lokal${fresh ? '?frisch=1' : ''}`)); } catch { return; }
    if (page.isConnected) draw();
  }
  function schedule() {
    clearTimeout(timer);
    const active = view.data.downloads.some((d) => d.status === 'laedt');
    timer = setTimeout(() => whenDropdownsClosed(async () => {
      if (!page.isConnected) return;
      if (document.visibilityState === 'visible') {
        const before = JSON.stringify(view.data);
        try { view.data = localizeNodes(await get(`/lokal${active ? '' : '?frisch=1'}`)); } catch { /* nächster Versuch */ }
        // Nur neu zeichnen, wenn sich etwas geändert hat – sonst bleibt die Seite, wie sie ist
        if (page.isConnected && JSON.stringify(view.data) !== before) { whenDropdownsClosed(draw); return; }
      }
      schedule();
    }), active ? 1000 : 15000);
  }

  function draw() {
    clear(page, head(), hero(), tabs(), view.tab === 'modelle' ? modelsTab() : view.tab === 'passt' ? matrixTab() : setupTab());
    schedule();
  }

  // --- Kopf und Modus -----------------------------------------------------------------------------------------
  function head() {
    const d = view.data;
    return h('div', { class: 'page-head' },
      h('div', {},
        h('h1', {}, t('lokal.lokaleKI')),
        h('p', { class: 'muted' }, t('lokal.sprachmodelleAufDenEigenen'))),
      d.admin ? h('div', { class: 'segmented lk-mode', role: 'tablist', 'aria-label': t('lokal.kiModus') },
        h('button', { type: 'button', class: d.mode === 'standard' ? 'active' : '', onClick: () => switchMode('standard') }, icon('globe', 15), t('lokal.standard')),
        h('button', { type: 'button', class: d.mode === 'lokal' ? 'active lokal' : '', onClick: () => switchMode('lokal') }, icon('shield', 15), t('lokal.lokal')))
        : h('span', { class: `badge ${d.mode === 'lokal' ? 'ok' : ''}` }, d.mode === 'lokal' ? t('lokal.lokalModus') : t('lokal.standardModus')));
  }

  async function switchMode(mode, model) {
    const d = view.data;
    if (mode === d.mode && !model) return;
    const chosen = model || d.model || d.installed[0]?.name;
    if (mode === 'lokal' && !chosen) { toast(t('lokal.bitteZuerstEinModell'), 'error'); view.tab = 'modelle'; draw(); return; }
    try {
      const result = await post('/lokal/modus', { mode, model: mode === 'lokal' ? chosen : '' });
      toast(mode === 'lokal' ? t('lokal.lokalModusAktivMit', { labelOf: labelOf(result.model) }) : t('lokal.standardModusAktiv'), 'ok');
      (result.notes || []).forEach((note) => toast(note));
      state.features.lokal = mode === 'lokal';
      window.dispatchEvent(new CustomEvent('aegis:lokal'));
      await refresh(true);
    } catch (error) { toast(error.message, 'error'); }
  }

  // Wer rechnet? automatisch, verteilen oder ein fester Rechner (Mac, KI-Rechner …)
  async function chooseNode(node, model) {
    const d = view.data;
    const pool = node === 'auto' || node === 'verteilen' ? d.installed : d.installed.filter((m) => m.nodes.some((n) => n.id === node));
    const chosen = model || (pool.some((m) => m.name === d.model) ? d.model : pool[0]?.name);
    if (!chosen) { toast(t('lokal.aufDiesemRechnerLiegt'), 'error'); view.node = node; draw(); return; }
    try {
      if (d.mode === 'lokal') await post('/lokal/modus', { mode: 'lokal', model: chosen, node });
      else await post('/lokal/modell', { model: chosen, node });
      const label = node === 'auto' ? t('lokal.automatischDerSchnellsteRechner') : node === 'verteilen' ? t('lokal.verteilenJedeAnfrageAn') : t('lokal.rechnetJetztAuf', { v1: d.nodes.find((n) => n.id === node)?.name || node });
      toast(`${label} · ${labelOf(chosen)}`, 'ok');
      await refresh(true);
    } catch (error) { toast(error.message, 'error'); }
  }

  function hero() {
    const d = view.data;
    const local = d.mode === 'lokal';
    const choice = d.choice || { mode: 'auto', node: '', fallback: true };
    const current = choice.mode === 'fest' ? choice.node : choice.mode;
    const info = d.installed.find((m) => m.name === d.model);
    const measured = info && d.target ? info.speed?.[d.target.id] : null;
    const estimate = d.target && d.fit[d.target.id]?.[d.model];
    const speed = measured ? t('lokal.woerterSGemessen', { tokens_per_second: num(measured.tokens_per_second, 1) }) : estimate?.fits ? t('lokal.woerterSGeschaetzt', { speed_tps: num(estimate.speed_tps) }) : '';
    const scope = [
      ['chat', t('lokal.chatTelegram'), true],
      ['heart', t('lokal.befinden'), true],
      ['book', t('lokal.wissenStichwortsuche'), true],
      ['search', t('lokal.websuche'), d.allow_web],
      ['mic', t('lokal.spracheLaeuftUeberDie'), false],
    ];
    const pool = choice.mode === 'fest' ? d.installed.filter((m) => m.nodes.some((n) => n.id === choice.node)) : d.installed;
    const select = h('select', { class: 'lk-select', 'aria-label': t('lokal.lokalesModell'), disabled: !d.admin || !pool.length,
      onChange: async () => {
        try {
          if (local) await switchMode('lokal', select.value); else { await post('/lokal/modell', { model: select.value }); await refresh(); }
        } catch (error) { toast(error.message, 'error'); }
      } },
    pool.length ? pool.map((m) => h('option', { value: m.name, selected: m.name === d.model }, `${m.label !== m.name ? `${m.label} · ` : ''}${m.name}`))
      : h('option', {}, t('lokal.nochKeinModellGeladen')));
    // Rechner mit dem gewählten Modell (fürs Verteilen)
    const holders = info ? info.nodes.filter((n) => n.online) : [];
    const runText = d.target
      ? [t('lokal.laeuftAuf', { name: d.target.name }), d.target.fallback_for ? t('lokal.ersatzIstNichtErreichbar', { choice_name: d.choice_name }) : '']
      : choice.mode === 'fest' ? t('lokal.istGeradeNichtErreichbar', { v1: d.choice_name || t('lokal.derGewaehlteRechner') }) : t('lokal.rechnerMitDemModell');
    const nodeButtons = d.nodes.map((n) => h('button', {
      type: 'button', role: 'tab', class: `lk-run-node ${current === n.id ? 'active' : ''} ${n.online ? '' : 'off'}`, disabled: !d.admin,
      title: n.online ? `${n.hardware?.summary || ''}` : n.error, onClick: () => chooseNode(n.id),
    }, h('span', { class: `lk-dot ${n.online ? (n.busy ? 'busy' : 'ok') : 'off'}` }), icon(n.via === 'aegis' || n.kind === 'rechner' ? 'server' : 'monitor', 14), n.name,
    n.busy ? h('small', { class: 'lk-busy' }, t('lokal.busyWith', { model: n.busy })) : null));
    const spreadNote = choice.mode === 'verteilen' && info
      ? (holders.length > 1 ? h('span', { class: 'small muted' }, icon('network', 13), t('lokal.gisVerteiltAufDie', { model: d.model, map: holders.map((n) => n.name).join(t('lokal.and')) }))
        : h('span', { class: 'small lk-warn-text' }, icon('info', 13), t('lokal.liegtNurAufZum', { model: d.model, v2: holders[0]?.name || t('lokal.einemRechner') }),
          d.admin ? spreadDownload(info) : null))
      : null;
    return h('section', { class: `lk-hero glass ${local ? 'is-local' : ''}` },
      h('div', { class: 'lk-hero-main' },
        h('div', { class: 'lk-hero-icon' }, icon(local ? 'shield' : 'globe', 30)),
        h('div', { class: 'lk-hero-text' },
          h('span', { class: 'lk-kicker' }, local ? t('lokal.lokalModusAktiv') : t('lokal.standardModus')),
          h('strong', {}, local ? (info?.label || d.model) : t('lokal.cloudAnbieterAusDen')),
          h('span', { class: 'muted' }, local
            ? [runText, speed && d.target ? ` · ${speed}` : '']
            : d.model ? t('lokal.fuerDenLokalModus', { v1: info?.label || d.model, v2: d.target ? t('lokal.onDevice', { name: d.target.name }) : '' }) : d.installed.length ? t('lokal.fuerDenLokalModus2') : t('lokal.fuerDenLokalModus3')))),
      h('div', { class: 'lk-hero-side' },
        h('label', { class: 'lk-model-pick' }, icon('cpu', 15), select),
        d.admin ? (local
          ? h('button', { class: 'btn', type: 'button', onClick: () => switchMode('standard') }, icon('globe', 15), t('lokal.zumStandardWechseln'))
          : h('button', { class: 'btn primary', type: 'button', disabled: !d.installed.length, onClick: () => switchMode('lokal', select.value) }, icon('shield', 15), t('lokal.lokalModusEinschalten'))) : null),
      d.nodes.length > 1 || choice.mode !== 'auto' ? h('div', { class: 'lk-run' },
        h('span', { class: 'lk-run-label' }, t('lokal.rechnetAuf')),
        h('div', { class: 'segmented lk-run-pick', role: 'tablist', 'aria-label': t('lokal.rechnerFuerDasLokale') },
          h('button', { type: 'button', role: 'tab', class: current === 'auto' ? 'active' : '', disabled: !d.admin, title: t('lokal.derSchnellsteErreichbareRechner'), onClick: () => chooseNode('auto') }, icon('bolt', 14), t('lokal.automatisch')),
          h('button', { type: 'button', role: 'tab', class: current === 'verteilen' ? 'active' : '', disabled: !d.admin, title: t('lokal.jedeAnfrageAnDen'), onClick: () => chooseNode('verteilen') }, icon('network', 14), t('lokal.verteilen')),
          nodeButtons),
        spreadNote,
        choice.mode === 'fest' ? h('label', { class: 'lk-fallback small' },
          h('input', { type: 'checkbox', checked: choice.fallback, disabled: !d.admin, onChange: async (event) => { await post('/lokal/einstellungen', { fallback: event.target.checked }); await refresh(true); } }),
          t('lokal.istErAusRechnet')) : null) : null,
      local ? h('div', { class: 'lk-scope' }, scope.map(([ic, label, on]) => h('span', { class: `lk-scope-item ${on ? 'on' : 'off'}` }, icon(on ? 'check' : 'x', 13), label))) : null,
      d.role === 'mac' ? h('p', { class: 'lk-relay-note small' }, icon('phone', 14),
        d.relay?.connected && d.share ? t('lokal.iphoneUndTelegramNutzen')
          : d.share ? t('lokal.verbindungZumPiWird') : t('lokal.derMacRechnetNicht')) : null);
  }

  function spreadDownload(info) {
    const d = view.data;
    const missing = d.nodes.filter((n) => n.online && !info.nodes.some((x) => x.id === n.id));
    if (!missing.length) return null;
    return missing.map((n) => h('button', { class: 'btn small', type: 'button', onClick: () => download(n, info.name) }, icon('download', 13), t('lokal.aufLaden', { name: n.name })));
  }

  function tabs() {
    const btn = (id, ic, label) => h('button', { type: 'button', role: 'tab', class: view.tab === id ? 'active' : '', onClick: () => { view.tab = id; route(id === 'modelle' ? '' : id); draw(); } }, icon(ic, 15), label);
    return h('div', { class: 'segmented lk-tabs', role: 'tablist' }, btn('modelle', 'layers', t('lokal.rechnerModelle')), btn('passt', 'table', t('lokal.welchesModellPasst')), btn('einrichten', 'settings', t('lokal.einrichten')));
  }
  // Adresse mitführen, ohne die Seite neu aufzubauen
  function route(sub) {
    const target = `#/lokal${sub ? `/${sub}` : ''}`;
    if (location.hash !== target) history.replaceState(null, '', target);
  }

  // --- Rechner & Modelle -----------------------------------------------------------------------------------------
  function nodeCard(node) {
    const d = view.data;
    const hw = node.hardware || {};
    const memory = hw.vram_gb || hw.ram_gb || 0;
    const largest = d.installed.filter((m) => m.nodes.some((n) => n.id === node.id)).length;
    const selected = view.node === node.id;
    return h('article', { class: `lk-node glass ${selected ? 'selected' : ''} ${node.online ? '' : 'offline'}`, onClick: () => { view.node = node.id; draw(); } },
      h('header', {},
        h('span', { class: 'lk-node-icon' }, icon(NODE_ICON[node.kind] || 'monitor', 20)),
        h('div', {},
          h('strong', {}, node.name),
          h('span', { class: 'small muted' }, nodeRole(node))),
        h('span', { class: `lk-dot ${node.online ? (node.busy ? 'busy' : 'ok') : node.ollama || node.reachable ? 'warn' : 'off'}`, title: node.online ? t('lokal.ollama', { ollama: node.ollama }) : node.error }),
      ),
      node.busy ? h('span', { class: 'lk-node-busy small' }, icon('pulse', 13), tn('lokal.rechnetGeradeAnfrage', node.busy)) : null,
      isChosen(node) ? h('span', { class: 'lk-node-chosen small' }, icon('check', 13), d.mode === 'lokal' ? t('lokal.rechnetFuerDenLokal') : t('lokal.gewaehltFuerDenLokal')) : null,
      isChosen(node) && node.agent_runs && node.kind !== 'hier' ? h('span', { class: 'lk-node-chosen small', title: t('lokal.datenbankenWerkzeugeUndNachdenken') }, icon('network', 13), t('lokal.ganzerChatLaeuftDort')) : null,
      hw.ram_gb ? [
        h('p', { class: 'lk-hw' }, hw.summary),
        h('div', { class: 'lk-meter', title: t('lokal.speicherDenEinModell') },
          h('span', {}, hw.apple_silicon ? t('lokal.fuerModelleNutzbar') : hw.vram_gb ? t('lokal.grafikspeicher') : t('lokal.arbeitsspeicher')),
          h('b', {}, `${num(memory, memory % 1 ? 1 : 0)} GB`),
          h('i', {}, h('em', { style: { width: `${Math.min(100, (memory / 128) * 100)}%` } }))),
        h('div', { class: 'lk-node-facts small' },
          h('span', {}, icon('bolt', 13), t('lokal.gbS', { v1: num(hw.gpu_bandwidth_gbs || hw.bandwidth_gbs) })),
          hw.disk_free_gb ? h('span', {}, icon('folder', 13), t('lokal.gbFrei', { disk_free_gb: num(hw.disk_free_gb) })) : null,
          h('span', {}, icon('layers', 13), tn('lokal.modell', largest))),
      ] : h('p', { class: 'small muted' }, node.scan_pending ? t('lokal.wartetAufDenScanner') : t('lokal.hardwareUnbekanntScannerStarten')),
      node.online ? null : h('p', { class: 'lk-node-error small' }, icon('alert', 13), node.error || t('lokal.nichtErreichbar')),
      d.admin ? h('footer', { onClick: (event) => event.stopPropagation() },
        node.kind === 'hier' ? h('button', { class: 'btn small', type: 'button', onClick: rescan }, icon('refresh', 13), t('lokal.neuScannen')) : null,
        node.via === 'aegis' ? [
          node.unpaired ? h('button', { class: 'btn small primary', type: 'button', onClick: () => pairDialog(node) }, icon('key', 13), t('lokal.neuKoppeln'))
            : h('button', { class: 'btn small', type: 'button', onClick: () => refreshHost(node) }, icon('refresh', 13), t('lokal.hardware')),
          h('button', { class: 'btn small danger', type: 'button', title: t('lokal.entfernen'), onClick: () => removeHost(node) }, icon('trash', 13)),
        ] : node.kind === 'rechner' ? [
          h('button', { class: 'btn small', type: 'button', onClick: () => scannerDialog(node) }, icon('cpu', 13), t('lokal.scanner')),
          h('button', { class: 'btn small', type: 'button', onClick: () => hardwareDialog(node) }, icon('edit', 13), t('lokal.eintragen')),
          h('button', { class: 'btn small danger', type: 'button', onClick: () => removeHost(node) }, icon('trash', 13)),
        ] : null,
        node.online && node.models?.length && !isChosen(node) ? h('button', { class: 'btn small', type: 'button', title: t('lokal.lokalesModellAufDiesem'), onClick: () => chooseNode(node.id) }, icon('bolt', 13), t('lokal.hierRechnen')) : null) : null);
  }
  function nodeRole(node) {
    const what = node.hardware?.os === 'windows' ? 'PC' : node.hardware?.os === 'macos' ? t('lokal.mac') : t('lokal.geraet');
    if (node.kind === 'geraet') {
      return node.via === 'pi' ? t('lokal.gisAufDemUeber', { what }) : t('lokal.gisAufDemGekoppelt', { what });
    }
    if (node.via === 'aegis') {
      const where = node.url ? ` · ${node.url.replace(/^https?:\/\//, '')}` : '';
      return node.via_device ? t('lokal.gisKIRechnerGerade', {  }) : t('lokal.gisKIRechner', { where, v2: node.agent_device ? t('lokal.auchUeberDenPi') : '' });
    }
    return node.kind === 'rechner' ? (node.url || t('lokal.weitererRechner')) : t('lokal.hierLaeuftGis');
  }
  function isChosen(node) {
    const c = view.data.choice;
    return c?.mode === 'fest' && c.node === node.id;
  }
  async function refreshHost(node) {
    try { await post(`/lokal/rechner/${encodeURIComponent(node.id)}/aktualisieren`); toast(t('lokal.hardwareNeuAbgefragt'), 'ok'); await refresh(true); } catch (error) { toast(error.message, 'error'); }
  }

  async function rescan() {
    try { await post('/lokal/scan'); toast(t('lokal.hardwareNeuGescannt'), 'ok'); await refresh(true); } catch (error) { toast(error.message, 'error'); }
  }
  async function removeHost(node) {
    if (!await confirmDialog(t('lokal.rechnerEntfernen'), t('lokal.verschwindetAusGisDie', { name: node.name }), t('lokal.entfernen'))) return;
    await del(`/lokal/rechner/${encodeURIComponent(node.id)}`);
    view.node = 'hier';
    await refresh(true);
  }

  function modelsTab() {
    const d = view.data;
    const box = h('div', { class: 'lk-body' });
    box.append(h('section', { class: 'lk-nodes' },
      d.nodes.map(nodeCard),
      d.admin ? h('button', { class: 'lk-node lk-add glass', type: 'button', onClick: addHostDialog }, icon('plus', 22), h('strong', {}, t('lokal.weiterenRechnerHinzufuegen')), h('span', { class: 'small muted' }, t('lokal.windowsPCMitGrafikkarte'))) : null));
    const downloads = d.downloads.filter((x) => x.status !== 'fertig' || Date.now() / 1000 - (x.finished || 0) < 8);
    if (downloads.length) box.append(h('section', { class: 'lk-downloads glass' }, h('h3', {}, icon('download', 17), t('lokal.downloads')), downloads.map(downloadRow)));
    box.append(mirrorSection(), installedSection(), embeddingSection(), catalogSection());
    return box;
  }

  /** Modelle angleichen: Was andere Geräte haben und hier fehlt – im Hintergrund holen oder anbieten (2026-12-01). */
  function mirrorSection() {
    const a = view.data.angleich;
    if (!a) return null;
    const missing = a.missing || [];
    const trainings = (a.trainings || []).filter((item) => !missing.some((m) => m.name === item.model));
    const loading = new Set(view.data.downloads.filter((x) => x.node === 'hier' && x.status === 'laedt').map((x) => x.as_name || x.model));
    const modes = [['auto', t('lokal.imHintergrund')], ['fragen', t('lokal.nurAnbieten')], ['aus', t('lokal.aus')]];
    const setMode = async (modus) => {
      try { await put('/lokal/angleichen/modus', { modus }); toast(modus === 'auto' ? t('lokal.fehlendeModelleKommenJetzt') : modus === 'fragen' ? t('lokal.fehlendeModelleWerdenNur') : t('lokal.angleichenAus'), 'ok'); await refresh(true); } catch (error) { toast(error.message, 'error'); }
    };
    const fetchOne = async (m) => {
      view.busy.add(`a:${m.name}`); draw();
      try { const r = await post('/lokal/angleichen', { model: m.name }); toast(r.status === 'fertig' ? t('lokal.istJetztAuchHier', { label: m.label }) : r.kind === 'trainiert' ? t('lokal.kommtSamtTrainingIm', { label: m.label }) : t('lokal.wirdGeladen', { label: m.label }), 'ok'); } catch (error) { toast(error.message, 'error'); }
      view.busy.delete(`a:${m.name}`); await refresh(true);
    };
    const fetchAll = async () => {
      try { const r = await post('/lokal/angleichen', { alle: true }); toast(r.started.length ? tn('lokal.modellGeholt', r.started.length) : t('lokal.nichtsZuHolen'), 'ok'); } catch (error) { toast(error.message, 'error'); }
      await refresh(true);
    };
    const kind = { laden: ['download', t('lokal.herunterladen')], exemplar: ['layers', t('lokal.exemplar')], trainiert: ['pen', t('lokal.trainedWord')] };
    const even = !missing.length && !trainings.length;
    const rows = missing.map((m) => h('div', { class: `lk-mirror-row ${m.fits ? '' : 'off'}` },
      h('div', { class: 'lk-mirror-name' }, h('strong', {}, m.label), m.label !== m.name ? h('code', { class: 'small' }, m.name) : null,
        h('span', { class: 'lk-chip' }, icon(kind[m.kind]?.[0] || 'download', 12), m.kind === 'exemplar' && m.base ? t('lokal.exemplarAus', { base: m.base }) : kind[m.kind]?.[1] || m.kind),
        m.on?.length ? h('span', { class: 'small muted' }, t('lokal.onDevices', { names: m.on.join(', ') })) : h('span', { class: 'small muted' }, t('lokal.imRegisterGeraetGerade'))),
      m.reason ? h('span', { class: 'small muted lk-mirror-why' }, m.reason) : null,
      loading.has(m.name) || loading.has(m.base) ? h('span', { class: 'lk-chip' }, icon('download', 12), t('lokal.laedt'))
        : view.data.admin && m.fits ? h('button', { class: 'btn small primary', type: 'button', disabled: view.busy.has(`a:${m.name}`), onClick: () => fetchOne(m) }, icon('download', 13), m.kind === 'trainiert' ? t('lokal.samtTrainingHolen') : t('lokal.holen')) : null));
    // Seit 0.68.0 reist jedes Training (auch DoRA/Voll als fertiges Modell) über den Pi – das andere Gerät muss nicht an sein
    const trainingNote = (task) => task.status === 'laeuft' ? t('lokal.wirdGeradeUebernommen', { v1: task.progress != null ? ` … ${task.progress} %` : ' …', v2: task.on_pi ? t('lokal.vomPi') : '' })
      : task.status === 'fehler' ? t('lokal.nichtUebernommen', { error: task.error })
        : task.status === 'wartet' && task.error ? task.error
          : task.on_pi ? t('lokal.liegtAufDemPi')
            : t('lokal.kommtUeberDenPi');
    const trainRows = trainings.map((task) => h('div', { class: 'lk-mirror-row' },
      h('div', { class: 'lk-mirror-name' }, h('strong', {}, labelOf(task.model)), h('span', { class: 'lk-chip' }, icon('pen', 12), t('lokal.training', { v1: task.dataset || task.name })),
        h('span', { class: 'small muted' }, t('lokal.trainiertAuf', { trained_on: task.trained_on }))),
      h('span', { class: `small ${task.status === 'fehler' ? 'lk-mirror-err' : 'muted'}` },
        trainingNote(task))));
    return h('section', { class: `lk-mirror glass ${even ? 'even' : ''}` },
      h('div', { class: 'lk-mirror-head' },
        h('h3', {}, icon('network', 17), t('lokal.aufAllenGeraetenGleich'),
          h('small', {}, even ? t('lokal.hatDieselbenModelleWie', { v1: a.device || t('lokal.diesesGeraet') }) : tn('lokal.aufDiesemGeraet', missing.length + trainings.length, { v3: a.device || t('lokal.here') }))),
        view.data.admin ? h('div', { class: 'segmented small', role: 'tablist', 'aria-label': t('lokal.modelleAngleichen') },
          modes.map(([key, text]) => h('button', { type: 'button', class: a.mode === key ? 'active' : '', onClick: () => setMode(key) }, text))) : null),
      even ? h('p', { class: 'small muted' }, icon('check', 13), t('lokal.neueModelleExemplareUnd'), a.mode === 'auto' ? t('lokal.vonSelbstImHintergrund') : a.mode === 'fragen' ? t('lokal.hierAlsAngebotZum') : t('lokal.nichtMehrVonSelbst'))
        : [h('p', { class: 'small muted' }, a.mode === 'auto' ? t('lokal.gisHoltDasNacheinander') : t('lokal.andereGeraeteHabenDiese')),
          rows, trainRows,
          view.data.admin && missing.filter((m) => m.fits).length > 1 ? h('div', { class: 'row' }, h('button', { class: 'btn small', type: 'button', onClick: fetchAll }, icon('download', 13), t('lokal.alleHolen'))) : null]);
  }

  /** Embedding-Modelle: damit Wissensdatenbanken „nur lokal“ indexiert werden können (Vorschlag: Qwen3-Embedding). */
  function embeddingSection() {
    const data = view.data;
    if (!data.embeddings?.length) return null;
    const node = data.nodes.find((n) => n.id === view.node) || data.nodes[0];
    const rec = data.embed_recommended?.[node.id];
    const installedHere = new Set(data.installed.filter((m) => m.nodes.some((n) => n.id === node.id)).map((m) => m.name));
    const loading = new Map(data.downloads.filter((x) => x.node === node.id && x.status === 'laedt').map((x) => [x.model, x]));
    const list = data.embeddings.slice().sort((a, b) => (b.tag === rec) - (a.tag === rec));
    return h('section', { class: 'lk-installed glass embed-card' },
      h('h3', {}, icon('book', 17), t('lokal.embeddingModellFuerLokale'),
        h('small', {}, data.local_kbs ? tn('lokal.datenbankNurLokal', data.local_kbs) : '')),
      h('p', { class: 'small muted' }, t('lokal.chatModelleWieQwen')),
      h('div', { class: 'embed-list' }, list.map((m) => {
        const dl = loading.get(m.tag);
        const pct = dl?.total ? Math.round((dl.completed / dl.total) * 100) : 0;
        return h('div', { class: `embed-item ${m.tag === rec ? 'rec' : ''}` },
          h('div', { class: 'row' }, h('strong', {}, m.name), m.tag === rec ? h('span', { class: 'lk-chosen', title: t('lokal.passtAmBestenZu', { name: node.name }) }, icon('star', 11), t('lokal.vorschlag')) : null),
          h('code', { class: 'small' }, m.tag),
          h('span', { class: 'small muted' }, t('lokal.gbDEDimensionen', { size_gb: num(m.size_gb, 2), stars: stars(m.german), dims: m.dims })),
          h('span', { class: 'small' }, m.note),
          installedHere.has(m.tag) ? h('span', { class: 'lk-have' }, icon('check', 14), t('lokal.installiert'))
            : dl ? h('div', { class: 'lk-bar small-bar', title: `${pct} %` }, h('i', { style: { width: `${pct}%` } }))
              : data.admin && node.online ? h('button', { class: `btn small ${m.tag === rec ? 'primary' : ''}`, type: 'button', onClick: () => download(node, m.tag, m.size_gb) }, icon('download', 14), t('lokal.herunterladen')) : null);
      })), rerankerPart(data, node, installedHere, loading));
  }

  /** Reranker: ein kleines lokales Modell liest die besten Treffer der Wissenssuche noch einmal und sortiert sie. */
  function rerankerPart(data, node, installedHere, loading) {
    if (!data.rerankers?.length) return null;
    const use = async (model) => {
      await put('/settings', { local_rerank_model: model });
      toast(t(model ? 'rerank.on' : 'rerank.off'));
      await refresh();
    };
    return h('div', { class: 'rerank-part' },
      h('h4', {}, icon('layers', 15), t('rerank.title')),
      h('p', { class: 'small muted' }, t('rerank.intro')),
      h('div', { class: 'embed-list' }, data.rerankers.map((m) => {
        const dl = loading.get(m.tag);
        const pct = dl?.total ? Math.round((dl.completed / dl.total) * 100) : 0;
        const active = data.rerank_model === m.tag;
        const anywhere = data.installed.some((x) => x.name === m.tag);
        return h('div', { class: `embed-item ${active ? 'rec' : ''}` },
          h('div', { class: 'row' }, h('strong', {}, m.name), active ? h('span', { class: 'lk-chosen' }, icon('check', 11), t('rerank.active')) : null),
          h('code', { class: 'small' }, m.tag),
          h('span', { class: 'small muted' }, `${num(m.size_gb, 2)} GB`),
          h('span', { class: 'small' }, t('rerank.note')),
          h('div', { class: 'row' },
            installedHere.has(m.tag) ? h('span', { class: 'lk-have' }, icon('check', 14), t('rerank.installed'))
              : dl ? h('div', { class: 'lk-bar small-bar', title: `${pct} %` }, h('i', { style: { width: `${pct}%` } }))
                : data.admin && node.online ? h('button', { class: 'btn small', type: 'button', onClick: () => download(node, m.tag, m.size_gb) }, icon('download', 14), t('rerank.download')) : null,
            data.admin && (anywhere || active) ? h('button', { class: `btn small ${active ? '' : 'primary'}`, type: 'button', onClick: () => use(active ? '' : m.tag) }, t(active ? 'rerank.turnOff' : 'rerank.turnOn')) : null));
      })));
  }

  function downloadRow(item) {
    const pct = item.total ? Math.round((item.completed / item.total) * 100) : 0;
    return h('div', { class: `lk-dl ${item.status}` },
      h('div', { class: 'lk-dl-top' },
        h('strong', {}, item.label || item.model), item.label ? h('code', { class: 'small' }, item.model) : null,
        h('span', { class: 'small muted' }, t('lokal.onDevices', { names: item.node_name })), h('span', { class: 'grow' }),
        h('span', { class: 'small' }, item.status === 'laedt' ? (item.total ? t('lokal.vonText', { gb: gb(item.completed), gb2: gb(item.total), pct }) : t('lokal.startet'))
          : item.status === 'fertig' ? t('lokal.fertig') : item.status === 'fehler' ? item.error : t('lokal.abgebrochen')),
        item.status === 'laedt' && d().admin ? h('button', { class: 'icon-btn', type: 'button', title: t('common.cancel'), onClick: async () => { await post('/lokal/download/abbrechen', { node: item.node, model: item.as_name || item.model }); await refresh(); } }, icon('x', 15)) : null),
      h('div', { class: 'lk-bar' }, h('i', { style: { width: `${item.status === 'fertig' ? 100 : pct}%` } })));
  }
  const d = () => view.data;
  const labelOf = (name) => view.data.installed.find((m) => m.name === name)?.label || name;

  function installedSection() {
    const data = view.data;
    const agentsFor = {};
    for (const a of data.agents || []) (agentsFor[a.model] ||= []).push(a.name);
    const rows = data.installed.map((m) => {
      const speeds = Object.entries(m.speed || {});
      return h('div', { class: `lk-inst ${m.name === data.model ? 'chosen' : ''}` },
        h('div', { class: 'lk-inst-name' },
          h('strong', {}, m.label || m.name), m.label && m.label !== m.name ? h('code', {}, m.name) : null,
          h('span', { class: `lk-src ${m.source}` }, SOURCE[m.source] || m.source),
          m.copy_of && m.copy_of !== m.origin ? h('span', { class: 'lk-copy-of small muted', title: t('lokal.kopieSamtTrainingTeilt') }, icon('copy', 12), t('lokal.kopieVon', { v1: m.copy_of_label || m.copy_of }))
            : m.copy_of ? h('span', { class: 'lk-copy-of small muted', title: t('lokal.eigenesExemplarAusDem') }, icon('layers', 12), `aus ${m.origin_label || m.copy_of_label || m.copy_of}`) : null,
          m.trained ? h('span', { class: 'lk-trained small', title: m.datasets?.length ? t('lokal.trainiertMit', { datasets: m.datasets.join(', ') }) : t('lokal.feingetunt') }, icon('pen', 12), m.datasets?.length ? t('lokal.trainiert', { datasets: m.datasets.join(', ') }) : 'trainiert')
            : m.source === 'kopie' ? h('span', { class: 'lk-fresh small', title: t('lokal.ohneFeintuningBereitZum') }, icon('spark', 12), t('lokal.frischOhneTraining')) : null,
          (agentsFor[m.name] || []).length ? h('span', { class: 'lk-users small' }, icon('users', 12), agentsFor[m.name].join(', ')) : null,
          m.name === data.model ? h('span', { class: 'lk-chosen' }, data.mode === 'lokal' ? t('lokal.activeWord') : t('lokal.gewaehlt')) : null),
        h('span', { class: 'lk-inst-size small muted' }, gb(m.size)),
        h('span', { class: 'lk-inst-nodes' }, m.nodes.map((n) => h('span', { class: `lk-chip ${n.online ? '' : 'off'}` }, icon('monitor', 12), n.name))),
        h('span', { class: 'lk-inst-speed small' }, speeds.length ? speeds.map(([node, s]) => `${num(s.tokens_per_second, 1)} W/s`).join(' · ') : h('span', { class: 'muted' }, t('lokal.nichtGemessen'))),
        data.admin ? h('span', { class: 'lk-inst-actions' },
          !m.embedding && !m.reranker && (m.name !== data.model || data.mode !== 'lokal') ? h('button', { class: 'btn small', type: 'button', onClick: () => switchMode('lokal', m.name) }, icon('shield', 13), t('lokal.verwenden')) : null,
          m.reranker ? h('span', { class: 'lk-cap small' }, icon('layers', 12), t('rerank.badge')) : m.embedding ? h('span', { class: 'lk-cap small' }, icon('book', 12), t('lokal.embeddingFuerWissen')) : h('button', { class: 'btn small', type: 'button', disabled: view.busy.has(`m:${m.name}`), onClick: () => measure(m) }, icon('clock', 13), view.busy.has(`m:${m.name}`) ? t('lokal.misst') : t('lokal.tempoMessen')),
          m.source === 'kopie' && !m.embedding && !m.reranker ? h('a', { class: 'btn small', href: `#/feintuning/training/neu?exemplar=${encodeURIComponent(m.name)}`, title: t('lokal.diesesExemplarMitEigenen') }, icon('pen', 13), t('lokal.trainieren')) : null,
          h('button', { class: 'btn small', type: 'button', title: t('lokal.anzeigenamenAendernErscheintUeberall'), onClick: () => renameModel(m) }, icon('edit', 13), t('common.rename')),
          h('button', { class: 'btn small', type: 'button', title: t('lokal.dasselbeModellNochEinmal'), onClick: () => copyModel(m) }, icon('copy', 13), t('lokal.nochEinExemplar')),
          h('button', { class: 'btn small danger', type: 'button', title: t('lokal.komplettLoeschen'), onClick: () => removeModel(m) }, icon('trash', 13), t('common.delete'))) : null);
    });
    return h('section', { class: 'lk-installed glass' },
      h('h3', {}, icon('layers', 17), t('lokal.installierteModelle'), h('small', {}, data.installed.length ? t('lokal.aufRechnerN', { installedCount: data.installed.length, size: new Set(data.installed.flatMap((m) => m.nodes.map((n) => n.id))).size }) : '')),
      rows.length ? rows : h('p', { class: 'muted small' }, t('lokal.nochKeineModelleUnten')));
  }

  async function measure(model) {
    view.busy.add(`m:${model.name}`);
    draw();
    try {
      const node = model.nodes.find((n) => n.id === view.node && n.online) || model.nodes.find((n) => n.online);
      const result = await post('/lokal/messen', { model: model.name, node: node?.id || '' });
      toast(t('lokal.aufWoerterJeSekunde', { name: model.name, node_name: result.node_name, tokens_per_second: num(result.tokens_per_second, 1) }), 'ok');
    } catch (error) { toast(error.message, 'error'); }
    view.busy.delete(`m:${model.name}`);
    await refresh(true);
  }

  async function removeModel(model) {
    const where = model.nodes.map((n) => n.name).join(', ');
    const shared = model.copy_of || view.data.installed.some((m) => m.copy_of === model.name);
    if (!await confirmDialog(t('lokal.loeschen', { v1: model.label || model.name }), shared
      ? t('lokal.diesesExemplarWirdVon', { where })
      : t('lokal.dasModellWirdKomplett', { where, gb: gb(model.size) }), shared ? t('lokal.exemplarLoeschen') : t('lokal.komplettLoeschen'))) return;
    try {
      const result = await post('/lokal/loeschen', { model: model.name });
      toast(t('lokal.geloescht', { v1: model.label || model.name }), 'ok');
      if (result.agents?.length) toast(tn('lokal.agentsBackToDefault', result.agents.length, { names: result.agents.join(', ') }));
      if (result.note) toast(result.note);
      if (result.mode) { state.features.lokal = false; window.dispatchEvent(new CustomEvent('aegis:lokal')); }
      await refresh(true);
    } catch (error) { toast(error.message, 'error'); }
  }

  // Eigener Name für ein Modell (eigenes Exemplar beim Kopieren/Laden, Anzeigename beim Umbenennen)
  function nameDialog({ title, intro, value = '', placeholder = t('lokal.zBVeraQwen'), confirm, run, extra = null }) {
    const input = h('input', { type: 'text', value, maxlength: 40, placeholder, 'aria-label': t('lokal.name') });
    const submit = async () => {
      const name = input.value.trim();
      if (name && name.length < 2) { toast(t('lokal.derNameBrauchtMindestens'), 'error'); return false; }
      await run(name);
      return true;
    };
    const dialog = modal({
      title, body: h('div', { class: 'form lk-name-form' }, h('p', { class: 'muted small' }, intro),
        h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('lokal.nameInGis')), input), extra),
      actions: [{ label: t('common.cancel') }, { label: confirm, kind: 'primary', run: () => submit() }],
    });
    input.addEventListener('keydown', async (event) => { if (event.key === 'Enter') { event.preventDefault(); try { if (await submit()) dialog.close(); } catch (error) { toast(error.message, 'error'); } } });
    input.select();
    return dialog;
  }

  function renameModel(model) {
    nameDialog({
      title: t('lokal.renameName', { name: model.label || model.name }), value: model.label && model.label !== model.name ? model.label : '',
      intro: t('lokal.derNeueNameErscheint', { name: model.name }),
      confirm: t('common.rename'),
      run: async (label) => {
        const result = await post('/lokal/umbenennen', { model: model.name, label });
        toast(t('lokal.heisstJetzt', { label: result.label }), 'ok');
        await refresh(true);
      },
    });
  }

  // Neues Exemplar: frisch ohne Training (Standard) oder bewusst als Kopie eines trainierten Modells (2026-11-30).
  // Die Auswahl erscheint überall, wo dasselbe Modell noch einmal entsteht: „Noch ein Exemplar“ in der Liste, „Noch
  // einmal“ und „Mit eigenem Namen laden“ im Katalog – sobald es von diesem Modell trainierte Fassungen gibt.
  const what = (m) => (m.datasets?.length ? m.datasets.join(', ') : t('lokal.feintuning'));
  const trainedFrom = (tag, node) => view.data.installed.filter((x) => x.trained && x.origin === tag && (!node || x.nodes.some((n) => n.id === node.id)));

  function toastCopy(result) {
    toast(result.fresh || !result.with_training
      ? (result.downloading?.length ? t('lokal.wirdFrischGeladenOhne', { label: result.label, copy_of: result.copy_of }) : t('lokal.frischAngelegtOhneTraining', { label: result.label, model: result.model }))
      : t('lokal.angelegtMitTraining', { label: result.label, model: result.model }), 'ok');
    (result.errors || []).forEach((e) => toast(e, 'error'));
  }

  function exemplarDialog({ title, baseLabel, trained, intro, confirm = t('lokal.exemplarAnlegen'), fresh, node }) {
    let pick = '';
    const option = (value, head, text) => h('label', { class: `lk-copy-choice ${value === pick ? 'on' : ''}` },
      h('input', { type: 'radio', name: 'lk-copy-mode', checked: value === pick, onChange: (event) => {
        pick = value;
        event.target.closest('.lk-copy-choices').querySelectorAll('.lk-copy-choice').forEach((el) => el.classList.toggle('on', el.contains(event.target)));
      } }),
      h('span', {}, h('strong', {}, head), h('span', { class: 'small muted' }, text)));
    const extra = h('div', { class: 'lk-copy-choices', role: 'radiogroup', 'aria-label': t('lokal.wieAnlegen') },
      option('', t('lokal.frischOhneTraining2'), t('lokal.neuAusWieFrisch', { baseLabel })),
      trained.map((item) => option(item.name, trained.length > 1 ? t('lokal.mitTrainingVonKopieren', { v1: item.label || item.name }) : t('lokal.mitTrainingKopieren'),
        t('lokal.uebernimmtAllesWasGelernt', { v1: item.label || item.name, what: what(item) }))));
    nameDialog({
      title, confirm, extra,
      intro: intro || t('lokal.standardmaessigEntstehtDasNeue', { baseLabel, map: trained.map((item) => item.label || item.name).join(', ') }),
      run: async (label) => {
        if (!label) throw new Error(t('lokal.bitteEinenNamenFuer'));
        if (!pick) return fresh(label);
        toastCopy(await post('/lokal/kopie', { model: pick, label, node: node?.id || '', with_training: true }));
        await refresh(true);
      },
    });
  }

  function copyModel(model, node) {
    const freshCopy = async (label) => {
      toastCopy(await post('/lokal/kopie', { model: model.name, label, node: node?.id || '' }));
      await refresh(true);
    };
    if (model.trained) {  // trainiertes Modell: frisch aus seinem Basismodell oder bewusst mit Training
      return exemplarDialog({ title: t('lokal.nochEinmal', { v1: model.label || model.name }), baseLabel: model.origin_label || model.origin || t('lokal.demBasismodell'), trained: [model], node, fresh: freshCopy,
        intro: t('lokal.inStecktSchonEin', { v1: model.label || model.name, what: what(model), v3: model.origin_label || model.origin || t('lokal.demBasismodell') }) });
    }
    const trained = trainedFrom(model.name, node);
    if (trained.length) {  // Basismodell, von dem es trainierte Fassungen gibt: frisch ist Standard, sichtbar gemacht
      return exemplarDialog({ title: t('lokal.nochEinmal', { v1: model.label || model.name }), baseLabel: model.label || model.name, trained, node, fresh: freshCopy });
    }
    nameDialog({
      title: t('lokal.nochEinmal', { v1: model.label || model.name }),
      intro: t('lokal.einWeiteresExemplarDesselben'),
      confirm: t('lokal.exemplarAnlegen'),
      run: async (label) => {
        if (!label) throw new Error(t('lokal.bitteEinenNamenFuer'));
        await freshCopy(label);
      },
    });
  }

  function downloadNamed(node, tag, size, verdict, label0 = '') {
    const fresh = (label) => download(node, tag, size, verdict, label);
    const trained = trainedFrom(tag, node);
    const intro = t('lokal.gisLaedtFrischAuf', { tag, v2: size ? t('lokal.gb', { size: num(size, 1) }) : '', name: node.name });
    if (trained.length) return exemplarDialog({ title: t('lokal.mitEigenemNamenLaden', { tag }), baseLabel: tag, trained, node, fresh, intro, confirm: t('lokal.anlegen') });
    nameDialog({
      title: t('lokal.mitEigenemNamenLaden', { tag }), value: label0, intro,
      confirm: t('lokal.herunterladen'),
      run: async (label) => {
        if (!label) throw new Error(t('lokal.bitteEinenNamenEingeben'));
        await fresh(label);
      },
    });
  }

  function catalogSection() {
    const data = view.data;
    const node = data.nodes.find((n) => n.id === view.node) || data.nodes[0];
    const fit = data.fit[node.id] || {};
    const recommended = data.recommended[node.id];
    const installedHere = new Set(data.installed.filter((m) => m.nodes.some((n) => n.id === node.id)).map((m) => m.name));
    const loading = new Map(data.downloads.filter((x) => x.node === node.id && x.status === 'laedt').map((x) => [x.model, x]));
    const copies = new Map();
    for (const x of data.installed) if (x.copy_of && x.nodes.some((n) => n.id === node.id)) copies.set(x.copy_of, [...(copies.get(x.copy_of) || []), x.label]);
    let models = data.catalog.slice();
    const f = view.filters;
    if (f.has('passt') && Object.keys(fit).length) models = models.filter((m) => fit[m.tag]?.fits);
    if (f.has('tools')) models = models.filter((m) => m.tools);
    if (f.has('vision')) models = models.filter((m) => m.vision);
    if (f.has('mistral')) models = models.filter((m) => m.maker === 'Mistral AI');
    if (f.has('finetune')) models = models.filter((m) => m.finetune);
    models.sort((a, b) => (b.tag === recommended) - (a.tag === recommended) || (fit[b.tag]?.fits || 0) - (fit[a.tag]?.fits || 0) || b.quality - a.quality || (fit[b.tag]?.speed_tps || 0) - (fit[a.tag]?.speed_tps || 0));
    const maxSpeed = Math.max(30, ...models.map((m) => fit[m.tag]?.speed_tps || 0));
    const custom = h('input', { class: 'lk-custom-input', placeholder: t('lokal.andereOllamaKennungZ'), 'aria-label': t('lokal.eigeneModellkennung') });
    return h('section', { class: 'lk-catalog' },
      h('div', { class: 'lk-catalog-head' },
        h('h3', { class: 'section-title' }, icon('spark', 17), t('lokal.modelleFuer'), h('span', { class: 'lk-for' }, node.name),
          node.hardware?.summary ? h('small', {}, node.hardware.summary) : null),
        h('div', { class: 'filter-chips' }, FILTERS.map(([id, label]) => h('button', {
          type: 'button', class: `filter-chip ${f.has(id) ? 'on' : ''}`,
          onClick: () => { if (f.has(id)) f.delete(id); else f.add(id); draw(); },
        }, label)))),
      Object.keys(fit).length ? null : h('p', { class: 'callout' }, icon('info', 16), t('lokal.fuerDiesenRechnerKennt')),
      h('div', { class: 'lk-grid' }, models.map((m) => {
        const v = fit[m.tag];
        const rating = RATING[v?.rating] || null;
        const dl = loading.get(m.tag);
        const pct = dl?.total ? Math.round((dl.completed / dl.total) * 100) : 0;
        return h('article', { class: `lk-model glass ${m.tag === recommended ? 'recommended' : ''} ${v && !v.fits ? 'nofit' : ''}` },
          m.tag === recommended ? h('span', { class: 'lk-ribbon' }, icon('star', 12), t('lokal.empfehlung')) : null,
          h('header', {},
            h('div', {}, h('strong', {}, m.name), h('span', { class: 'small muted' }, t('lokal.mrdParameter', { maker: m.maker, params_b: num(m.params_b, m.params_b < 10 ? 1 : 0), v3: m.moe ? t('lokal.activeParams', { n: num(m.active_b, 1) }) : '' }))),
            rating ? h('span', { class: `lk-rating ${rating.cls}` }, rating.label) : null),
          h('code', { class: 'lk-tag' }, m.tag),
          v && v.fits ? h('div', { class: 'lk-speed', title: t('lokal.geschaetzteWoerterTokenJe') },
            h('div', { class: 'lk-speed-bar' }, h('i', { class: rating?.cls, style: { width: `${Math.max(4, Math.min(100, (v.speed_tps / maxSpeed) * 100))}%` } })),
            h('span', {}, h('b', {}, `≈ ${num(v.speed_tps, v.speed_tps < 10 ? 1 : 0)}`), t('lokal.woerterS'), h('span', { class: 'muted' }, PLACE[v.place] || ''))) : null,
          h('div', { class: 'lk-facts small' },
            h('span', {}, icon('download', 12), `${num(m.size_gb, 1)} GB`),
            h('span', { title: t('lokal.speicherbedarfBeimAusfuehren') }, icon('cpu', 12), t('lokal.brauchtGB', { need_gb: num(m.need_gb, 1) })),
            h('span', { title: t('lokal.deutsch') }, `DE ${stars(m.german)}`)),
          h('div', { class: 'lk-caps' },
            m.tools ? h('span', { class: 'lk-cap' }, icon('tool', 12), t('lokal.werkzeuge')) : null,
            m.vision ? h('span', { class: 'lk-cap' }, icon('image', 12), t('lokal.bilder')) : null,
            m.thinking ? h('span', { class: 'lk-cap' }, icon('memory', 12), t('lokal.denktNach')) : null,
            m.finetune ? h('span', { class: 'lk-cap' }, icon('pen', 12), t('lokal.feintuning')) : null,
            h('span', { class: 'lk-cap muted' }, t('lokal.kKontext', { context_k: m.context_k }))),
          h('p', { class: 'small' }, v?.warn || m.note),
          h('footer', {},
            installedHere.has(m.tag) ? h('span', { class: 'lk-have' }, icon('check', 14), t('lokal.installiert')) : null,
            dl ? h('div', { class: 'lk-bar small-bar', title: `${pct} %` }, h('i', { style: { width: `${pct}%` } }))
              : installedHere.has(m.tag) ? (data.admin && node.online ? h('button', { class: 'btn small', type: 'button', title: t('lokal.dasselbeModellNochEinmal2'), onClick: () => copyModel(data.installed.find((x) => x.name === m.tag), node) }, icon('copy', 14), t('lokal.nochEinmalFrisch')) : null)
                : data.admin && node.online ? [h('button', { class: 'btn small', type: 'button', onClick: () => download(node, m.tag, m.size_gb, v) }, icon('download', 14), t('lokal.herunterladen')),
                  h('button', { class: 'icon-btn lk-named', type: 'button', title: t('lokal.mitEigenemNamenLaden2'), 'aria-label': t('lokal.mitEigenemNamenLaden3'), onClick: () => downloadNamed(node, m.tag, m.size_gb, v) }, icon('edit', 14))] : null,
            dl ? h('span', { class: 'small muted' }, `${pct} %`) : null,
            copies.get(m.tag)?.length ? h('span', { class: 'lk-copies small muted', title: copies.get(m.tag).join(', ') }, icon('copy', 12), `${copies.get(m.tag).length} ${copies.get(m.tag).length > 1 ? t('lokal.exemplare') : t('lokal.exemplar')}`) : null,
            trainedFrom(m.tag, node).length ? h('span', { class: 'lk-copies lk-trained-count small', title: t('lokal.trainiertNeueExemplareEntstehen', { map: trainedFrom(m.tag, node).map((x) => x.label || x.name).join(', ') }) }, icon('pen', 12), `${trainedFrom(m.tag, node).length} trainiert`) : null));
      })),
      data.admin && node.online ? h('form', { class: 'lk-custom', onSubmit: (event) => { event.preventDefault(); if (custom.value.trim()) download(node, custom.value.trim()); } },
        custom, h('button', { class: 'btn', type: 'submit' }, icon('download', 14), t('lokal.laden'))) : null);
  }

  async function download(node, tag, size, verdict, label = '') {
    if (verdict && !verdict.fits && !await confirmDialog(t('lokal.passtNichtGut'), t('lokal.brauchtRundGBMehr', { tag, need_gb: num(verdict.need_gb, 1), name: node.name }), t('lokal.trotzdemLaden'))) return;
    try {
      const result = await post('/lokal/download', { node: node.id, model: tag, label });
      toast(result.copied ? t('lokal.angelegtLagSchonDa', { label: result.label, tag }) : t('lokal.downloadVonGestartet', { v1: label ? `„${label}“ (${tag})` : tag, v2: size ? t('lokal.gb', { size: num(size, 1) }) : '' }), 'ok');
      await refresh(true);
    } catch (error) { toast(error.message, 'error'); }
  }

  // --- Rechner hinzufügen und Scanner ------------------------------------------------------------------------------
  function commandBox(commands) {
    const copy = (text) => h('button', { class: 'icon-btn', type: 'button', title: t('lokal.kopieren'), onClick: () => { navigator.clipboard?.writeText(text); toast(t('lokal.kopiert'), 'ok'); } }, icon('copy', 15));
    return h('div', { class: 'lk-commands' },
      h('p', { class: 'small' }, t('lokal.aufDemAnderenRechner')),
      h('div', { class: 'lk-cmd' }, h('code', {}, commands.python), copy(commands.python)),
      h('div', { class: 'lk-cmd' }, h('code', {}, commands.curl), copy(commands.curl)),
      h('p', { class: 'small muted' }, t('lokal.derCodeGilt24')));
  }

  function addHostDialog() {
    const body = h('div', { class: 'lk-add-pick' },
      h('button', { type: 'button', class: 'lk-add-option recommended', onClick: () => { dialog.close(); pairDialog(); } },
        h('span', { class: 'lk-add-icon' }, icon('server', 22)),
        h('span', {}, h('strong', {}, t('lokal.gisKIRechner2'), h('em', {}, t('lokal.recommended'))),
          h('span', { class: 'small muted' }, t('lokal.windowsPCZB')))),
      h('button', { type: 'button', class: 'lk-add-option', onClick: () => { dialog.close(); ollamaHostDialog(); } },
        h('span', { class: 'lk-add-icon' }, icon('network', 22)),
        h('span', {}, h('strong', {}, t('lokal.offenesOllama')),
          h('span', { class: 'small muted' }, t('lokal.einRechnerAufDem')))));
    const dialog = modal({ title: t('lokal.weiterenRechnerHinzufuegen'), body, actions: [] });
    return dialog;
  }

  function pairDialog(node) {
    const url = h('input', { placeholder: t('lokal.zB192168'), 'aria-label': t('lokal.adresse'), value: node?.url?.replace(/^https?:\/\//, '') || '' });
    const code = h('input', { placeholder: t('lokal.zBK7QXM2PA'), 'aria-label': t('lokal.kopplungscode'), class: 'lk-code-input', autocomplete: 'off', spellcheck: 'false' });
    const name = h('input', { placeholder: t('lokal.optionalZBKI'), 'aria-label': t('lokal.name'), value: node?.name || '' });
    const body = h('div', { class: 'form' },
      h('ol', { class: 'lk-pair-steps small' },
        h('li', {}, t('lokal.aufDemWindowsPC'), h('strong', {}, 'Aegis-Setup.exe'), t('lokal.githubReleasesDerKI')),
        h('li', {}, t('lokal.amPCInGis')),
        h('li', {}, t('lokal.hierEintragenMacPi'))),
      h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('lokal.adresseDesPCs')), url, h('span', { class: 'field-help' }, t('lokal.nurHeimnetzOderTailscale'))),
      h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('lokal.kopplungscodeVomPC')), code, h('span', { class: 'field-help' }, t('lokal.8Zeichen30Minuten'))),
      h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('lokal.nameInGis')), name));
    const dialog = modal({
      title: node ? t('lokal.neuKoppeln2', { name: node.name }) : t('lokal.gisKIRechnerKoppeln'), body,
      actions: [{ label: t('lokal.koppeln'), kind: 'primary', run: async () => {
        try {
          const result = await post('/lokal/rechner/koppeln', { url: url.value.trim(), code: code.value.trim(), name: name.value.trim() });
          clear(body, h('div', { class: 'lk-paired' }, h('span', { class: 'lk-paired-icon' }, icon('check', 26)),
            h('div', {}, h('strong', {}, t('lokal.istGekoppelt', { name: result.name })), h('p', { class: 'small muted' }, result.summary || ''),
              h('p', { class: 'small' }, result.ollama?.online ? t('lokal.ollamaLaeuftDortJetzt') : t('lokal.ollamaLaeuftDortNoch')))));
          dialog.overlay.querySelector('.modal-actions')?.remove();
          view.node = result.id;
          await refresh(true);
          return false;
        } catch (error) { toast(error.message, 'error'); return false; }
      } }],
    });
    setTimeout(() => (url.value ? code : url).focus(), 50);
    return dialog;
  }

  function ollamaHostDialog() {
    const name = h('input', { placeholder: t('lokal.zBGamingPC'), 'aria-label': t('lokal.name') });
    const url = h('input', { placeholder: t('lokal.zB1921682'), 'aria-label': t('lokal.adresse') });
    const body = h('div', { class: 'form' },
      h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('lokal.name')), name),
      h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('lokal.adresseDesRechnersOllama')), url,
        h('span', { class: 'field-help' }, t('lokal.nurRechnerImEigenen'))));
    const dialog = modal({
      title: t('lokal.offenesOllamaHinzufuegen'), body,
      actions: [{ label: t('lokal.hinzufuegen'), kind: 'primary', run: async () => {
        try {
          const result = await post('/lokal/rechner', { name: name.value.trim() || 'Rechner', url: url.value.trim() });
          clear(body, h('p', {}, h('strong', {}, name.value.trim() || t('lokal.rechner')), t('lokal.istEingetragenJetztDie', { url: result.url })), commandBox(result.commands));
          dialog.overlay.querySelector('.modal-actions')?.remove();
          await refresh(true);
          return false;
        } catch (error) { toast(error.message, 'error'); return false; }
      } }],
    });
    return dialog;
  }

  async function scannerDialog(node) {
    try {
      const result = await post(`/lokal/rechner/${encodeURIComponent(node.id)}/code`);
      modal({ title: t('lokal.hardwareVonScannen', { name: node.name }), body: commandBox(result.commands), actions: [{ label: t('common.done'), kind: 'primary', run: () => { refresh(true); } }] });
    } catch (error) { toast(error.message, 'error'); }
  }

  function hardwareDialog(node) {
    const hw = node.hardware || {};
    const ram = h('input', { type: 'number', min: 1, step: 1, value: hw.ram_gb || 16 });
    const chip = h('input', { placeholder: t('lokal.zBAppleM4'), value: hw.chip || '' });
    const gpu = h('input', { placeholder: t('lokal.zBRTX4070'), value: (hw.gpus || []).find((g) => g.vendor !== 'apple')?.name || '' });
    const vram = h('input', { type: 'number', min: 0, step: 1, value: hw.vram_gb && !hw.apple_silicon ? hw.vram_gb : 0 });
    modal({
      title: t('lokal.hardwareVonEintragen', { name: node.name }),
      body: h('div', { class: 'form form-grid' },
        h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('lokal.arbeitsspeicherGB')), ram),
        h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('lokal.prozessorChip')), chip),
        h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('lokal.grafikkarte')), gpu),
        h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('lokal.grafikspeicherGB')), vram)),
      actions: [{ label: t('common.save'), kind: 'primary', run: async () => {
        try {
          await put(`/lokal/rechner/${encodeURIComponent(node.id)}/hardware`, { ram_gb: Number(ram.value), chip: chip.value, gpu: gpu.value, vram_gb: Number(vram.value) || 0 });
          await refresh(true);
        } catch (error) { toast(error.message, 'error'); return false; }
      } }],
    });
  }

  // --- Übersicht Modelle × Hardware --------------------------------------------------------------------------------
  function matrixTab() {
    const box = h('section', { class: 'lk-matrix-wrap glass' }, h('p', { class: 'muted' }, t('lokal.laedt2')));
    (async () => {
      view.matrix = view.matrix || await get('/lokal/matrix');
      const m = view.matrix;
      clear(box,
        h('div', { class: 'lk-matrix-head' },
          h('div', {}, h('h3', {}, icon('table', 17), t('lokal.welchesModellPasstZu')),
            h('p', { class: 'small muted' }, t('lokal.geschaetzteWoerterJeSekunde'))),
          h('div', { class: 'lk-legend small' }, Object.entries(RATING).map(([key, r]) => h('span', {}, h('i', { class: r.cls }), r.label)))),
        h('div', { class: 'lk-matrix-scroll' },
          h('table', { class: 'lk-matrix' },
            h('thead', {}, h('tr', {}, h('th', { class: 'lk-mx-model' }, t('lokal.modell2')), h('th', {}, t('lokal.groesse')),
              m.columns.map((c) => h('th', { class: c.own ? 'own' : '', title: c.summary }, c.own ? h('span', { class: 'lk-own' }, t('lokal.ihrRechner')) : null, c.name)))),
            h('tbody', {}, m.rows.map((row) => h('tr', {},
              h('th', { class: 'lk-mx-model' }, h('strong', {}, row.name), h('code', {}, row.tag)),
              h('td', { class: 'small muted' }, `${num(row.size_gb, 1)} GB`),
              row.cells.map((cell, index) => h('td', { class: `lk-cell ${RATING[cell.rating]?.cls || 'r-no'} ${m.columns[index].own ? 'own' : ''}`, title: cell.fits ? t('lokal.woerterS2', { speed_tps: num(cell.speed_tps, 1), v2: PLACE[cell.place] || '' }) : t('lokal.passtNicht') },
                cell.fits ? [h('b', {}, num(cell.speed_tps, cell.speed_tps < 10 ? 1 : 0)), cell.place === 'teilweise' ? h('small', {}, t('lokal.partly')) : null] : '–'))))))));
    })().catch((error) => clear(box, h('p', { class: 'error-line' }, error.message)));
    return box;
  }

  // --- Tempo und Modell-Routing (2026-11-27) ---------------------------------------------------------------
  function speedPanel(data, toggle, save) {
    const profiles = h('div', { class: 'lk-route-profiles' }, h('p', { class: 'muted small' }, t('lokal.laedt2')));
    const result = h('div', { class: 'lk-route-result', 'aria-live': 'polite' });
    const question = h('input', { placeholder: t('lokal.zBWieMache'), 'aria-label': t('lokal.frageZumAusprobieren'), value: view.routeText || '',
      onKeydown: (event) => { if (event.key === 'Enter') { event.preventDefault(); test(); } } });
    async function test() {
      const text = question.value.trim();
      if (!text) return;
      view.routeText = text;
      clear(result, h('p', { class: 'muted small' }, t('lokal.pruefe')));
      try {
        const r = await post('/lokal/routing/testen', { text });
        const answers = r.ranking.find((x) => x.model === r.answers);
        clear(result,
          h('p', { class: 'lk-route-verdict' }, icon('shuffle', 15),
            r.choice ? [t('lokal.esAntwortet'), h('strong', {}, r.choice.label), t('lokal.insteadOf', { label: r.current_label }), r.choice.reason ? h('span', { class: 'muted' }, ` – ${r.choice.reason}`) : null]
              : [t('lokal.esBleibtBei'), h('strong', {}, r.current_label || t('lokal.demGewaehltenModell')), h('span', { class: 'muted' }, r.enabled ? t('lokal.keinAnderesModellPasst') : t('lokal.dasRoutingIstAus'))]),
          r.areas.length ? h('p', { class: 'small muted' }, t('lokal.erkannt', { areas: r.areas.join(', ') })) : null,
          h('ol', { class: 'lk-route-rank' }, r.ranking.map((x) => h('li', { class: x === answers ? 'win' : '' },
            h('span', { class: 'lk-route-name' }, x.label, x.model === r.current ? h('small', {}, t('lokal.gewaehlt2')) : null),
            h('span', { class: 'lk-route-bar' }, h('i', { style: `width:${Math.max(2, Math.round(x.score * 100))}%` })),
            h('b', {}, `${Math.round(x.score * 100)} %`)))));
      } catch (error) { clear(result, h('p', { class: 'error-line' }, error.message)); }
    }
    (async () => {
      const r = await get('/lokal/routing');
      clear(profiles, r.models.length ? r.models.map((p) => h('div', { class: `lk-route-card ${p.trained ? 'trained' : ''}` },
        h('div', { class: 'lk-route-head' }, h('strong', {}, p.label), h('code', {}, p.model)),
        h('div', { class: 'lk-route-tags' }, p.domains.length ? p.domains.map((d) => h('span', { class: 'lk-cap' }, d.label)) : h('span', { class: 'lk-cap muted' }, t('lokal.general'))),
        p.datasets.length ? h('p', { class: 'small' }, icon('layers', 12), t('lokal.trainiertMit2'), p.datasets.map((d, i) => [i ? ', ' : '', h('strong', {}, d.name), t('lokal.beispiele', { examples: num(d.examples) })])) : null,
        p.team.length ? h('p', { class: 'small muted' }, icon('users', 12), t('lokal.kiTeam', { team: p.team.join(', ') })) : null,
        p.keywords.length ? h('p', { class: 'small muted lk-route-words' }, p.keywords.join(' · ')) : null))
        : h('p', { class: 'muted small' }, t('lokal.nochKeineLokalenModelle')));
      if (view.routeText) test();
    })().catch((error) => clear(profiles, h('p', { class: 'error-line' }, error.message)));
    return h('section', { class: 'panel glass lk-speed' },
      h('h3', {}, icon('bolt', 17), t('lokal.4TempoUndModell')),
      h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('lokal.modellImSpeicherHalten')),
        h('select', { disabled: !data.admin, 'aria-label': t('lokal.modellImSpeicherHalten'), onChange: (event) => save({ keep_alive: event.target.value }) },
          [['immer', t('lokal.immerKeineLadezeitEmpfohlen')], ['24h', t('lokal.24StundenNachDer')], ['2h', t('lokal.2StundenNachDer')], ['30m', t('lokal.30MinutenGibtSpeicher')]]
            .map(([value, label]) => h('option', { value, selected: (data.settings.keep_alive || 'immer') === value }, label))),
        h('span', { class: 'field-help' }, t('lokal.ein8BModellBraucht'))),
      toggle(t('lokal.modellVorladen'), t('lokal.beimOeffnenDesChats'), data.settings.preload, (on) => save({ preload: on })),
      toggle(t('lokal.modellRouting'), t('lokal.passtEineFrageKlar'), data.settings.routing, (on) => save({ routing: on })),
      h('div', { class: 'lk-route-try' }, h('span', { class: 'field-label' }, t('lokal.ausprobierenWelchesModellWuerde')),
        h('div', { class: 'inline-form' }, question, h('button', { class: 'btn', type: 'button', onClick: test }, icon('shuffle', 14), t('lokal.pruefen'))), result),
      h('span', { class: 'field-label' }, t('lokal.wofuerSichIhreModelle')), profiles);
  }

  // --- Einrichten -----------------------------------------------------------------------------------------------
  function setupTab() {
    const data = view.data;
    const here = data.nodes[0];
    const os = here.hardware?.os;
    const urlInput = h('input', { value: data.settings.ollama_url, 'aria-label': t('lokal.ollamaAdresse') });
    const toggle = (label, help, checked, onChange) => h('label', { class: 'field switch-field' },
      h('div', {}, h('span', { class: 'field-label' }, label), h('span', { class: 'field-help' }, help)),
      h('span', { class: 'switch' }, h('input', { type: 'checkbox', checked, disabled: !data.admin, onChange: (event) => onChange(event.target.checked) }), h('i')));
    const save = async (body) => { try { await post('/lokal/einstellungen', body); toast(t('lokal.gespeichert'), 'ok'); await refresh(true); } catch (error) { toast(error.message, 'error'); } };
    return h('div', { class: 'lk-setup' },
      h('section', { class: 'panel glass' },
        h('h3', {}, icon('download', 17), t('lokal.1LaufzeitOllama'), h('span', { class: `badge ${here.online ? 'ok' : 'pending'}` }, here.online ? t('lokal.laeuft', { ollama: here.ollama }) : t('lokal.nichtGefunden'))),
        h('p', { class: 'small' }, t('lokal.ollamaFuehrtDieModelle')),
        h('div', { class: 'lk-install' },
          h('div', { class: os === 'macos' ? 'current' : '' }, h('strong', {}, t('lokal.mac')), h('span', { class: 'small' }, t('lokal.ollamaComDownloadOllama')), h('code', {}, 'brew install ollama')),
          h('div', { class: os === 'linux' ? 'current' : '' }, h('strong', {}, t('lokal.linuxRaspberryPi')), h('code', {}, 'curl -fsSL https://ollama.com/install.sh | sh')),
          h('div', { class: os === 'windows' ? 'current' : '' }, h('strong', {}, t('lokal.windows')), h('span', { class: 'small' }, t('lokal.ollamaComDownloadOllamaSetup')))),
        h('div', { class: 'inline-form' }, urlInput,
          data.admin ? h('button', { class: 'btn', type: 'button', onClick: () => save({ ollama_url: urlInput.value }) }, t('common.save')) : null,
          h('button', { class: 'btn', type: 'button', onClick: () => refresh(true) }, icon('refresh', 14), t('lokal.erneutPruefen'))),
        here.online ? null : h('p', { class: 'lk-node-error small' }, icon('alert', 13), here.error)),
      h('section', { class: 'panel glass' },
        h('h3', {}, icon('phone', 17), t('lokal.2IPhoneUndTelegram')),
        data.role === 'mac' ? toggle(t('lokal.macRechnetFuerIPhone'), t('lokal.dasIPhoneFragtDen'), data.share, (on) => save({ share: on }))
          : data.role === 'pi' ? h('div', { class: 'small' }, data.nodes.filter((n) => n.kind === 'geraet').length
            ? data.nodes.filter((n) => n.kind === 'geraet').map((n) => h('p', {}, h('span', { class: `lk-dot ${n.online ? 'ok' : 'off'}` }), ' ', h('strong', {}, n.name), n.online ? t('lokal.rechnetMit') : t('lokal.zuletztGemeldet', { v1: n.last_seen ? relTime(n.last_seen) : 'nie' })))
            : h('p', {}, t('lokal.nochKeinGekoppelterMac')))
            : h('p', { class: 'small' }, t('lokal.laeuftGisAufDem'))),
      h('section', { class: 'panel glass' },
        h('h3', {}, icon('shield', 17), t('lokal.3WasImLokal')),
        toggle(t('lokal.websucheImLokalModus'), t('lokal.ausGisSuchtNicht'), data.allow_web, (on) => save({ allow_web: on })),
        h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('lokal.kontextfensterLokalerModelle')),
          h('select', { disabled: !data.admin, onChange: (event) => save({ context: Number(event.target.value) }) },
            [[8192, t('lokal.8000TokenWenig')], [16384, t('lokal.16000TokenEmpfohlen')], [32768, t('lokal.32000TokenLange')], [65536, t('lokal.64000TokenViel')]]
              .map(([value, label]) => h('option', { value, selected: data.settings.context === value }, label))),
          h('span', { class: 'field-help' }, t('lokal.wieVielGespraechWerkzeuge'))),
        h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('lokal.nachdenkenLokalerModelle')),
          h('select', { disabled: !data.admin, 'aria-label': t('lokal.nachdenkenLokalerModelle'), onChange: (event) => save({ think: event.target.value }) },
            [['auto', t('lokal.automatischEmpfohlen')], ['aus', t('lokal.nieAmSchnellsten')], ['an', t('lokal.immerGruendlichLangsamer')]]
              .map(([value, label]) => h('option', { value, selected: (data.settings.think || 'auto') === value }, label))),
          h('span', { class: 'field-help' }, t('lokal.reasoningModelleWieQwen'))),
        h('ul', { class: 'lk-rules small' },
          h('li', {}, t('lokal.chatTelegramAuftraegeOSINT')),
          h('li', {}, t('lokal.schnellerChatKurzeNachrichten')),
          h('li', {}, t('lokal.befindenAufWunschSchreibt')),
          h('li', {}, t('lokal.wissensdatenbankenSuchenNachStichwoertern')),
          h('li', {}, t('lokal.spracheingabeUndVorlesenSind')),
          h('li', {}, t('lokal.istKeinRechnerMit')))),
      speedPanel(data, toggle, save),
      h('section', { class: 'panel glass' },
        h('h3', {}, icon('search', 17), t('lokal.5TiefenrechercheInDer')),
        h('p', { class: 'small' }, t('lokal.dasLokaleModellKann')),
        h('a', { class: 'btn', href: '#/recherche/tief' }, icon('radar', 14), t('lokal.zurOSINTRecherche'))));
  }

  draw();
  return () => clearTimeout(timer);
}
