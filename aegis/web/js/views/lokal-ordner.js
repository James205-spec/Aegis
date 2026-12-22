// Model folder (2026-12-15): open the local models in Explorer/Finder, drop another model in (.gguf or a
// safetensors folder → Ollama model), download through Ollama, install or start Ollama. Backend: aegis/localai/ordner.py.
// i18n: all texts from the catalog
import { get, post } from '../api.js';
import { onLongPress } from '../native.js';
import { actionSheet, clear, h, icon, modal, toast, whenDropdownsClosed } from '../ui.js';
import { lazy, locale, t } from '../i18n.js';

if (!document.getElementById('lokal-css')) {
  document.head.append(h('link', { id: 'lokal-css', rel: 'stylesheet', href: '/static/css/lokal.css' }));
}

const EXPLORER = lazy(() => ({ windows: t('lokalordner.imExplorerOeffnen'), macos: t('lokalordner.imFinderOeffnen'), linux: t('lokalordner.imDateimanagerOeffnen') }));
const SHOW = lazy(() => ({ windows: t('lokalordner.imExplorerZeigen'), macos: t('lokalordner.imFinderZeigen'), linux: t('lokalordner.ordnerOeffnen') }));
const STATE = lazy(() => ({
  neu: ['', t('lokalordner.neu')], kopiert: ['pending', t('lokalordner.wirdNochKopiert')], laeuft: ['pending', t('lokalordner.wirdUebernommen')],
  fertig: ['ok', t('lokalordner.inOllama')], fehler: ['failed', t('lokalordner.fehler')], ungueltig: ['failed', t('lokalordner.keineGGUFDatei')],
}));
const PHASE = lazy(() => ({ prueft: t('lokalordner.prueftDieDatei'), uebergibt: t('lokalordner.uebergibtAnOllama'), 'legt an': t('lokalordner.legtDasModellAn') })); // keys are the server's phase names
const GB = 1024 ** 3;
const size = (bytes) => (bytes >= GB ? `${(bytes / GB).toLocaleString(locale(), { maximumFractionDigits: 1 })} GB`
  : `${Math.max(1, Math.round(bytes / 1024 ** 2)).toLocaleString(locale())} MB`);

export async function renderModellordner(main) {
  const page = h('div', { class: 'page wide lokal mo-page' });
  clear(main, page);
  const view = { data: await get('/lokal/ordner'), uploads: new Map() };
  let timer = 0;

  async function refresh() {
    try { view.data = await get('/lokal/ordner'); } catch { return; }
    if (page.isConnected) draw();
  }
  function schedule() {
    clearTimeout(timer);
    const d = view.data;
    const busy = d.inbox.entries.some((e) => ['laeuft', 'kopiert'].includes(e.state)) || d.downloads.some((x) => x.status === 'laedt')
      || d.install.status === 'laedt' || d.install.status === 'installiert' || view.uploads.size;
    timer = setTimeout(() => whenDropdownsClosed(async () => {
      if (!page.isConnected) return;
      if (document.visibilityState === 'visible') {
        const before = JSON.stringify(view.data);
        try { view.data = await get('/lokal/ordner'); } catch { /* nächster Versuch */ }
        if (page.isConnected && JSON.stringify(view.data) !== before) { draw(); return; }
      }
      schedule();
    }), busy ? 1500 : 6000);
  }

  function draw() {
    const d = view.data;
    clear(page,
      h('div', { class: 'page-head' },
        h('div', {},
          h('a', { class: 'back', href: '#/labor' }, icon('chevron', 14), t('lokalordner.labor')),
          h('h1', {}, t('lokalordner.modellordner')),
          h('p', { class: 'muted' }, t('lokalordner.woDieLokalenKI')))),
      runtime(d),
      inbox(d),
      installed(d),
      library(d));
    schedule();
  }

  async function open(was, model = '') {
    try {
      const result = await post('/lokal/ordner/oeffnen', { was, model });
      toast(t('lokalordner.geoeffnet', { path: result.path }), 'ok');
    } catch (error) { toast(error.message, 'error'); }
  }

  function pathRow(path, was, d) {
    const copy = h('button', { class: 'icon-btn', type: 'button', title: t('lokalordner.pfadKopieren'), 'aria-label': t('lokalordner.pfadKopieren'), onClick: () => { navigator.clipboard?.writeText(path); toast(t('lokalordner.pfadKopiert'), 'ok'); } }, icon('copy', 15));
    return h('div', { class: 'mo-path' },
      icon('folder', 16), h('code', {}, path), copy,
      d.can_open && d.admin ? h('button', { class: 'btn small primary', type: 'button', onClick: () => open(was) }, icon('external', 14), EXPLORER[d.os] || EXPLORER.linux) : null);
  }

  // --- Ollama ----------------------------------------------------------------------------------------------------
  function runtime(d) {
    const o = d.ollama;
    const inst = d.install || {};
    const pct = inst.total ? Math.round((inst.done / inst.total) * 100) : 0;
    if (o.online && inst.status !== 'laedt') {
      return h('section', { class: 'mo-runtime glass ok' },
        h('span', { class: 'mo-runtime-ico' }, icon('server', 20)),
        h('div', {}, h('strong', {}, t('lokalordner.ollamaLaeuft', { version: o.version })), h('span', { class: 'small muted' }, d.ollama_here ? t('lokalordner.aufDiesemRechnerLaedt') : t('lokalordner.unterDieModelleLiegen', { url: o.url }))));
    }
    const actions = [];
    if (inst.status === 'laedt' || inst.status === 'installiert') {
      actions.push(h('div', { class: 'mo-install' }, h('div', { class: 'lk-bar small-bar' }, h('i', { style: { width: `${inst.status === 'installiert' ? 100 : pct}%` } })),
        h('span', { class: 'small muted' }, inst.status === 'installiert' ? t('lokalordner.wirdInstalliert') : t('lokalordner.laedtVonOllamaCom', { pct }))));
    } else if (d.admin && d.can_open && o.installed) {
      actions.push(h('button', { class: 'btn primary', type: 'button', onClick: () => runtimeAction('starten') }, icon('play', 14), t('lokalordner.ollamaStarten')));
    } else if (d.admin && d.can_open && d.os !== 'linux') {
      actions.push(h('button', { class: 'btn primary', type: 'button', onClick: () => runtimeAction('installieren') }, icon('download', 14), t('lokalordner.ollamaInstallieren')));
    }
    return h('section', { class: 'mo-runtime glass warn' },
      h('span', { class: 'mo-runtime-ico' }, icon('alert', 20)),
      h('div', {},
        h('strong', {}, o.installed ? t('lokalordner.ollamaIstInstalliertLaeuft') : t('lokalordner.ollamaFehltNoch')),
        h('span', { class: 'small muted' }, t('lokalordner.ollamaFuehrtDieModelle')),
        inst.status === 'fehler' ? h('span', { class: 'small error-line' }, inst.error) : null,
        !d.can_open || d.os === 'linux' ? h('span', { class: 'small' }, t('lokalordner.imTerminal'), h('code', {}, d.linux_command)) : null),
      h('div', { class: 'mo-runtime-act' }, actions));
  }

  async function runtimeAction(aktion) {
    try {
      await post('/lokal/ordner/ollama', { aktion });
      toast(aktion === 'starten' ? t('lokalordner.ollamaStartet') : t('lokalordner.ollamaWirdVonOllama'), 'ok');
      setTimeout(refresh, 1500);
    } catch (error) { toast(error.message, 'error'); }
  }

  // --- Eingang -----------------------------------------------------------------------------------------------------
  function inbox(d) {
    const box = d.inbox;
    const picker = h('input', { type: 'file', accept: '.gguf', hidden: true, onChange: () => { [...picker.files].forEach(upload); picker.value = ''; } });
    const zone = h('div', { class: 'mo-drop', tabindex: 0, role: 'button', 'aria-label': t('lokalordner.ggufDateiHineinlegen'),
      onClick: () => picker.click(), onKeydown: (event) => { if (event.key === 'Enter') picker.click(); },
      onDragover: (event) => { event.preventDefault(); zone.classList.add('over'); },
      onDragleave: () => zone.classList.remove('over'),
      onDrop: (event) => { event.preventDefault(); zone.classList.remove('over'); [...event.dataTransfer.files].forEach(upload); } },
    icon('upload', 22), h('strong', {}, t('lokalordner.modellHierHineinziehen')),
    h('span', { class: 'small muted' }, d.can_open ? t('lokalordner.oderDieDateiIm') : t('lokalordner.ggufDateiAblegenOder')), picker);
    const uploads = [...view.uploads.values()].map((u) => h('div', { class: 'mo-entry glass' },
      h('span', { class: 'mo-entry-ico' }, icon('upload', 16)),
      h('div', { class: 'mo-entry-main' }, h('strong', {}, u.name), h('span', { class: 'small muted' }, t('lokalordner.wirdHochgeladen', { size: size(u.total) }))),
      h('div', { class: 'mo-entry-state' }, h('div', { class: 'lk-bar small-bar' }, h('i', { style: { width: `${u.pct}%` } })), h('span', { class: 'small muted' }, `${u.pct} %`))));
    return h('section', { class: 'panel glass mo-section' },
      h('div', { class: 'mo-section-head' },
        h('h3', {}, icon('download', 17), t('lokalordner.neuesModellHineinlegen')),
        d.admin ? h('label', { class: 'mo-auto small' },
          h('span', { class: 'switch' }, h('input', { type: 'checkbox', checked: box.auto, onChange: (event) => setAuto(event.target.checked) }), h('i')),
          t('lokalordner.selbstUebernehmen')) : null),
      h('p', { class: 'small' }, t('lokalordner.eineGgufDateiZ')),
      pathRow(box.path, 'eingang', d),
      d.admin ? zone : null,
      h('div', { class: 'mo-list' }, uploads, box.entries.length ? box.entries.map((e) => entry(e, d))
        : uploads.length ? null : h('p', { class: 'muted small mo-empty' }, t('lokalordner.derOrdnerIstLeer'))));
  }

  function entry(e, d) {
    const [cls, label] = STATE[e.state] || STATE.neu;
    const pct = e.total ? Math.round((e.done / e.total) * 100) : 0;
    const actions = [];
    if (d.admin && e.state === 'neu') actions.push(h('button', { class: 'btn small primary', type: 'button', onClick: () => take(e) }, icon('plus', 14), t('lokalordner.uebernehmen')));
    if (d.admin && e.state === 'fehler') actions.push(h('button', { class: 'btn small', type: 'button', onClick: () => retry(e) }, icon('retry', 14), t('lokalordner.nochEinmal')));
    return h('div', { class: `mo-entry glass ${e.state}` },
      h('span', { class: 'mo-entry-ico' }, icon(e.folder ? 'folder' : 'cube', 16)),
      h('div', { class: 'mo-entry-main' },
        h('strong', {}, e.file),
        h('span', { class: 'small muted' }, `${size(e.size)} · ${e.kind === 'safetensors' ? t('lokalordner.safetensorsDateien', { files: e.files }) : 'GGUF'}`,
          e.state === 'fertig' && e.model ? ['  → ', h('code', {}, e.model)] : null),
        e.error ? h('span', { class: 'small error-line' }, e.error) : null),
      h('div', { class: 'mo-entry-state' },
        e.state === 'laeuft' ? [h('div', { class: 'lk-bar small-bar' }, h('i', { style: { width: `${pct}%` } })), h('span', { class: 'small muted' }, `${PHASE[e.phase] || 'startet'} · ${pct} %`)]
          : h('span', { class: `badge ${cls}` }, label),
        actions));
  }

  function take(e) {
    const name = h('input', { value: e.label, maxlength: 40, 'aria-label': t('lokalordner.nameDesModells') });
    modal({
      title: t('lokalordner.inOllamaUebernehmen'),
      body: h('div', { class: 'form' },
        h('p', { class: 'small' }, t('lokalordner.wirdZuEinemOllama', { file: e.file, size: size(e.size) })),
        h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('lokalordner.name')), name, h('span', { class: 'field-help' }, t('lokalordner.dieOllamaKennungEntsteht')))),
      actions: [{ label: t('lokalordner.uebernehmen'), kind: 'primary', run: async () => {
        try { await post('/lokal/ordner/uebernehmen', { key: e.key, label: name.value.trim() }); toast(t('lokalordner.wirdUebernommen'), 'ok'); await refresh(); } catch (error) { toast(error.message, 'error'); return false; }
      } }],
    });
    setTimeout(() => name.select(), 50);
  }

  async function retry(e) {
    try { await post('/lokal/ordner/vergessen', { key: e.key }); await refresh(); } catch (error) { toast(error.message, 'error'); }
  }

  async function setAuto(on) {
    try { await post('/lokal/ordner/auto', { on }); toast(on ? t('lokalordner.neueModelleUebernimmtGis') : t('lokalordner.neueModelleNurAuf'), 'ok'); await refresh(); } catch (error) { toast(error.message, 'error'); }
  }

  function upload(file) {
    if (!/\.gguf$/i.test(file.name)) { toast(t('lokalordner.bitteEineGgufDatei'), 'error'); return; }
    const id = `${file.name}-${Date.now()}`;
    view.uploads.set(id, { name: file.name, total: file.size, pct: 0 });
    draw();
    const xhr = new XMLHttpRequest();
    xhr.open('PUT', `/api/lokal/ordner/datei?name=${encodeURIComponent(file.name)}`);
    xhr.withCredentials = true;
    xhr.upload.onprogress = (event) => {
      const item = view.uploads.get(id);
      if (!item || !event.lengthComputable) return;
      const pct = Math.round((event.loaded / event.total) * 100);
      if (pct !== item.pct) { item.pct = pct; if (page.isConnected) draw(); }
    };
    xhr.onloadend = () => {
      view.uploads.delete(id);
      if (xhr.status >= 200 && xhr.status < 300) toast(t('lokalordner.liegtImModellordner', { name: file.name }), 'ok');
      else {
        let message = t('lokalordner.hochladenFehlgeschlagen');
        try { message = JSON.parse(xhr.responseText).detail || message; } catch { /* keine JSON-Antwort */ }
        toast(message, 'error');
      }
      refresh();
    };
    xhr.send(file);
  }

  // --- Installierte Modelle ---------------------------------------------------------------------------------------
  function installed(d) {
    const dir = d.ollama_dir;
    return h('section', { class: 'panel glass mo-section' },
      h('div', { class: 'mo-section-head' },
        h('h3', {}, icon('layers', 17), t('lokalordner.modelleInOllama')),
        d.ollama_here && dir.bytes ? h('span', { class: 'small muted' }, t('lokalordner.belegtFrei', { size: size(dir.bytes), size2: size(dir.free) })) : null),
      d.ollama_here ? [
        h('p', { class: 'small' }, t('lokalordner.ollamaSpeichertJedesModell')),
        pathRow(dir.path, 'ollama', d),
      ] : h('p', { class: 'small muted' }, t('lokalordner.ollamaLaeuftUnterDie', { url: d.ollama.url })),
      h('div', { class: 'mo-list' }, d.installed.length ? d.installed.map((m) => model(m, d)) : h('p', { class: 'muted small mo-empty' }, d.ollama.online ? t('lokalordner.nochKeinModellGeladen') : t('lokalordner.ollamaLaeuftNicht'))));
  }

  function model(m, d) {
    const show = d.can_open && d.admin && m.file ? () => open('modell', m.name) : null;
    const row = h('div', { class: 'mo-entry glass' },
      h('span', { class: 'mo-entry-ico' }, icon(m.imported ? 'upload' : 'cube', 16)),
      h('div', { class: 'mo-entry-main' },
        h('strong', {}, m.label),
        h('span', { class: 'small muted' }, h('code', {}, m.name), ` · ${size(m.size)}${m.quant ? ` · ${m.quant}` : ''}${m.imported ? t('lokalordner.ausDemModellordner') : ''}`),
        m.file ? h('span', { class: 'small muted mo-file' }, `blobs/${m.file}`) : null),
      show ? h('div', { class: 'mo-entry-state' }, h('button', { class: 'btn small', type: 'button', onClick: show }, icon('folder', 14), SHOW[d.os] || SHOW.linux)) : null);
    if (show) onLongPress(row, () => actionSheet({ title: m.label, actions: [{ label: SHOW[d.os] || SHOW.linux, run: show }] }));
    return row;
  }

  // --- Download über Ollama ---------------------------------------------------------------------------------------
  function library(d) {
    const input = h('input', { placeholder: t('lokalordner.zBQwen38b'), 'aria-label': t('lokalordner.ollamaKennung'), autocapitalize: 'off', spellcheck: 'false' });
    const running = d.downloads.filter((x) => x.status === 'laedt' || x.status === 'fehler');
    return h('section', { class: 'panel glass mo-section' },
      h('div', { class: 'mo-section-head' }, h('h3', {}, icon('globe', 17), t('lokalordner.ueberOllamaHerunterladen'))),
      h('p', { class: 'small' }, t('lokalordner.jedesModellAusDer'), h('a', { href: '#/lokal/hardware' }, t('lokalordner.hardwareCheck')), '.'),
      d.admin ? h('form', { class: 'inline-form', onSubmit: async (event) => {
        event.preventDefault();
        const tag = input.value.trim();
        if (!tag) return;
        try { await post('/lokal/download', { node: 'hier', model: tag }); toast(t('lokalordner.ollamaLaedt', { tag }), 'ok'); input.value = ''; await refresh(); } catch (error) { toast(error.message, 'error'); }
      } }, input, h('button', { class: 'btn primary', type: 'submit', disabled: !d.ollama.online }, icon('download', 14), t('lokalordner.laden'))) : null,
      running.length ? h('div', { class: 'mo-list' }, running.map((x) => {
        const pct = x.total ? Math.round((x.completed / x.total) * 100) : 0;
        return h('div', { class: 'mo-entry glass' },
          h('span', { class: 'mo-entry-ico' }, icon('download', 16)),
          h('div', { class: 'mo-entry-main' }, h('strong', {}, x.label || x.model), h('span', { class: 'small muted' }, x.status === 'fehler' ? x.error : `${x.phase || t('lokalordner.laedt')}${x.total ? t('lokalordner.vonText', { size: size(x.completed), size2: size(x.total) }) : ''}`)),
          h('div', { class: 'mo-entry-state' }, x.status === 'fehler' ? h('span', { class: 'badge failed' }, t('lokalordner.fehler'))
            : [h('div', { class: 'lk-bar small-bar' }, h('i', { style: { width: `${pct}%` } })), h('span', { class: 'small muted' }, `${pct} %`)]));
      })) : null);
  }

  draw();
  return () => clearTimeout(timer);
}
