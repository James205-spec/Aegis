// Verkehrskameras (2026-12-12): öffentliche Verkehrskameras um eine Adresse (Umkreis erweiterbar) oder in einer
// ganzen Stadt bzw. einem Dorf – in der 3D-Ansicht wie „Adresse in 3D“, als Liste, und jede Kamera lässt sich öffnen.
// Erreichbar aus dem Widget „Adresse in 3D“ der Startseite (#/verkehrskameras?ort=…), aus dem Chat und über Telegram.
// Bilder und Videos holt Ægis selbst ab (/api/verkehrskameras/…/bild) – die Seite lädt nichts von fremden Servern.
// 0.80.0: Ansichten 3D-Karte · Kamerawand (alle Livebilder als
// Raster) · Merkliste (gemerkte Kameras, auch im Startseiten-Widget „Lieblingskameras“), Diashow im Kamera-Fenster.
// i18n: all texts from the catalog
import { del, get, post, put } from '../api.js';
import { liveTile } from '../kamerabild.js';
import { onLongPress } from '../native.js';
import { siteViewer } from '../scene3d.js';
import { actionSheet, clear, h, icon, modal, relTime, toast } from '../ui.js';
import { state } from '../app.js';
import { lazy, locale, t, tn } from '../i18n.js';

const RADII = [0.5, 1, 2, 5, 10, 25, 50];
const REFRESH_MS = 20000;
const SLIDE_MS = 8000;
const WALL_PAGE = 24;
const VIEWS = lazy(() => [['3d', t('cams.3dKarte'), 'cube'], ['wand', t('cams.kamerawand'), 'grid'], ['merkliste', t('cams.merkliste'), 'star']]);
const km = (m) => (m >= 1000 ? `${(m / 1000).toLocaleString(locale(), { maximumFractionDigits: 1 })} km` : `${Math.round(m / 10) * 10} m`);
const STATE_TEXT = lazy(() => ({ ok: '', aus: t('cams.switchedOff'), ohne_schluessel: t('cams.schluesselFehlt'), fehler: t('cams.nichtErreichbar'), kein_gebiet: t('cams.hierKeineKameras') }));

let busy = false;

// Liegen alle Kameras nahe der Mitte (ganze Stadt, Kameras nur im Zentrum), rückt die Ansicht näher heran
function fitZoom(site) {
  const far = Math.max(0, ...(site.pins || []).map((p) => Math.hypot(p.x, p.y)));
  if (!far) return 0.85;
  return Math.max(0.85, Math.min(2.6, (0.85 * (site.radius || far)) / (far * 1.25)));
}

function sourceLine(result) {
  return h('div', { class: 'vk-sources' }, (result.sources || []).map((s) => {
    const needsKey = s.state === 'ohne_schluessel';
    const text = s.state === 'ok' ? `${s.count} ${s.count === 1 ? t('cams.kamera') : t('cams.kameras')}` : STATE_TEXT[s.state] || s.state;
    const body = [h('i', { class: `vk-dot ${s.state === 'ok' ? (s.count ? 'on' : 'zero') : s.state}` }), h('strong', {}, s.name), h('span', {}, text)];
    const title = [s.note, s.error].filter(Boolean).join(' ') || undefined;
    if (needsKey && state.user?.role === 'admin') return h('a', { class: 'vk-source', href: '#/einstellungen?tab=schluessel', title }, ...body, icon('chevron', 12));
    return h('span', { class: 'vk-source', title }, ...body);
  }), ...(result.sources || []).filter((s) => s.note && s.state !== 'kein_gebiet').map((s) => h('p', { class: 'vk-note' }, icon('info', 14), h('span', {}, `${s.name}: ${s.note}`))));
}

function summary(result) {
  const n = result.cameras.length;
  const where = result.mode === 'ort' ? t('cams.imGanzenOrt', { v1: result.area?.name || result.query }) : t('cams.imUmkreisVonUm', { km: km(result.radius_m), query: result.query });
  return n === 0 ? t('cams.noPublicCameras', { where }) : tn('cams.publicCameras', n, { where });
}

/** Kamera öffnen: aktuelles Bild (alle 20 s neu), Video falls vorhanden, Diashow, Merken, Link zum Anbieter,
 *  vor/zurück. ctx = { cams, base(cam) → …/bild-Präfix, viewer, searchId (Merken möglich), favs(), onFavs(list) }. */
function openCamera(ctx, index) {
  const { cams, viewer } = ctx;
  let current = index;
  let timer = 0;
  let slideTimer = 0;
  let blobUrl = '';
  const img = h('img', { class: 'vk-live-img', alt: '' });
  const stage = h('div', { class: 'vk-live' }, img, h('div', { class: 'vk-live-wait' }, h('span', { class: 'vk-spin' }), t('cams.bildWirdGeholt')));
  const meta = h('div', { class: 'vk-live-meta' });
  const stamp = h('small', { class: 'vk-live-stamp muted' });
  const tools = h('div', { class: 'vk-live-tools' });
  const release = () => { if (blobUrl) URL.revokeObjectURL(blobUrl); blobUrl = ''; };
  const label = (cam, i) => (cam.n ? `${cam.n}. ${cam.title}` : `${i + 1}. ${cam.title}`);
  const withImage = () => cams.map((c, i) => (c.has_image ? i : -1)).filter((i) => i >= 0);

  function stampText() {
    if (!slideTimer) return t('cams.standAktualisiertSichAlle', { v1: new Date().toLocaleTimeString(locale()) });
    const list = withImage();
    return t('cams.diashowKameraVonWechselt', { v1: list.indexOf(current) + 1, listCount: list.length, v3: SLIDE_MS / 1000 });
  }

  async function load() {
    const cam = cams[current];
    if (!cam.has_image) {
      const only = cam.kind === 'standort';
      clear(stage, h('div', { class: 'vk-live-none' }, icon('cctv', 28),
        h('p', {}, only ? t('cams.veroeffentlichtFuerDieseKamera', { provider: cam.provider }) : t('cams.dieseKameraStelltKein')),
        h('small', { class: 'muted' }, only ? t('cams.einBildGibtEs') : t('cams.ueberBeimAnbieterOeffnen'))));
      return;
    }
    try {
      const response = await fetch(`${ctx.base(cam)}/bild?t=${Date.now()}`, { credentials: 'same-origin' });
      if (!response.ok) throw new Error((await response.json().catch(() => ({}))).detail || t('cams.fehler', { status: response.status }));
      const blob = await response.blob();
      if (cams[current] !== cam || !stage.isConnected) return;
      release();
      blobUrl = URL.createObjectURL(blob);
      img.src = blobUrl;
      if (!img.isConnected) clear(stage, img);
      stage.querySelector('.vk-live-wait')?.remove();
      stamp.textContent = stampText();
    } catch (error) {
      if (cams[current] !== cam || !stage.isConnected) return;
      clear(stage, h('div', { class: 'vk-live-none bad' }, icon('alert', 26), h('p', {}, error.message)));
      stamp.textContent = '';
    }
  }

  function stopSlides() { clearInterval(slideTimer); slideTimer = 0; }
  function go(i) { stopSlides(); current = i; show(); }
  function toggleSlides() {
    if (slideTimer) { stopSlides(); show(); return; }
    const list = withImage();
    if (list.length < 2) { toast(t('cams.fuerEineDiashowBraucht'), 'info'); return; }
    if (!cams[current].has_image) current = list[0];
    slideTimer = setInterval(() => {
      if (!stage.isConnected) return stopSlides();
      if (document.visibilityState !== 'visible') return;
      const order = withImage();
      current = order[(order.indexOf(current) + 1) % order.length];
      show();
    }, SLIDE_MS);
    show();
  }

  async function toggleFav(cam) {
    const saved = ctx.favs().find((f) => f.id === cam.id);
    try {
      const out = saved ? await del(`/verkehrskameras/merkliste/${encodeURIComponent(saved.fav)}`)
        : await post(`/verkehrskameras/${ctx.searchId}/kamera/${encodeURIComponent(cam.id)}/merken`, {});
      ctx.onFavs(out.favorites);
      toast(saved ? t('cams.vonDerMerklisteGenommen', { title: cam.title }) : t('cams.gemerktAuchImStartseiten', { title: cam.title }), 'ok');
      show(false);
    } catch (error) { toast(error.message, 'bad'); }
  }

  function show(reload = true) {
    const cam = cams[current];
    clearInterval(timer);
    if (reload) {
      release();
      img.removeAttribute('src');
      clear(stage, img, h('div', { class: 'vk-live-wait' }, h('span', { class: 'vk-spin' }), t('cams.bildWirdGeholt')));
    }
    dialog.overlay.querySelector('.modal header h2').textContent = label(cam, current);
    const where = cam.dist_m !== undefined ? t('cams.away', { km: km(cam.dist_m) }) : cam.label;
    clear(meta, h('span', { class: 'vk-badge' }, String(cam.n || current + 1)),
      h('span', {}, [cam.subtitle, where].filter(Boolean).join(' · ')),
      h('span', { class: 'chip' }, cam.provider), cam.kind === 'webcam' ? h('span', { class: 'chip' }, t('cams.webcam')) : null,
      cam.kind === 'standort' ? h('span', { class: 'chip' }, t('cams.nurStandort')) : null);
    const link = cam.page || cam.player;
    const saved = ctx.favs().some((f) => f.id === cam.id);
    const canSave = Boolean(ctx.searchId) || saved;
    clear(tools,
      h('button', { class: 'btn ghost', type: 'button', disabled: current === 0, onClick: () => go(current - 1) }, h('span', { class: 'vk-flip' }, icon('chevron', 14)), t('cams.vorherige')),
      h('button', { class: `btn ${slideTimer ? 'primary' : 'ghost'} vk-slides`, type: 'button', 'aria-pressed': String(Boolean(slideTimer)), onClick: toggleSlides },
        icon(slideTimer ? 'pause' : 'play', 14), slideTimer ? t('cams.diashowAnhalten') : t('cams.diashow')),
      cam.has_video ? h('button', { class: 'btn', type: 'button', onClick: () => {
        clearInterval(timer); stopSlides();
        clear(stage, h('video', { class: 'vk-live-img', src: `${ctx.base(cam)}/video`, controls: true, autoplay: true, muted: true, playsinline: true }));
        stamp.textContent = t('cams.kurzesVideoDerKamera');
      } }, icon('play', 14), t('cams.video')) : null,
      h('button', { class: 'btn ghost', type: 'button', onClick: () => load() }, icon('refresh', 14), t('cams.neuLaden')),
      canSave && cam.kind !== 'standort' ? h('button', { class: `btn ghost vk-fav ${saved ? 'on' : ''}`, type: 'button', 'aria-pressed': String(saved), onClick: () => toggleFav(cam) },
        icon('star', 14), saved ? t('cams.gemerkt') : t('cams.merken')) : null,
      link ? h('a', { class: 'btn ghost', href: link, target: '_blank', rel: 'noopener noreferrer' }, icon('external', 14), t('cams.beimAnbieter')) : null,
      h('button', { class: 'btn ghost', type: 'button', disabled: current === cams.length - 1, onClick: () => go(current + 1) }, t('cams.naechste'), icon('chevron', 14)));
    viewer?.markPin?.(cam.n || 0);
    if (reload) load(); else stamp.textContent = cam.has_image ? stampText() : '';
    if (cam.has_image && !slideTimer) timer = setInterval(() => { if (document.visibilityState === 'visible') load(); }, REFRESH_MS);
  }

  const dialog = modal({ title: label(cams[current], current), wide: true, sheetClass: 'vk-sheet',
    body: h('div', { class: 'vk-cam' }, stage, meta, stamp, tools),
    onClose: () => { clearInterval(timer); stopSlides(); release(); viewer?.markPin?.(0); } });
  show();
  if (ctx.slideshow) toggleSlides();
}

/** Kamerawand: alle Kameras mit Bild als Raster, jedes Bild aktualisiert sich (nur sichtbare Kacheln). */
function cameraWall(ctx, { empty = null } = {}) {
  const items = ctx.cams.map((cam, i) => ({ cam, i })).filter(({ cam }) => cam.has_image);
  const without = ctx.cams.length - items.length;
  if (!items.length) return empty || h('div', { class: 'vk-empty' }, icon('grid', 30), h('h3', {}, t('cams.keineKameraMitBild')), h('p', { class: 'muted' }, t('cams.dieKamerasHierZeigen')));
  let shown = 0;
  const grid = h('div', { class: 'vk-wall', role: 'list' });
  const more = h('button', { class: 'btn ghost vk-wall-more', type: 'button', onClick: () => page() });
  function page() {
    const next = items.slice(shown, shown + WALL_PAGE);
    grid.append(...next.map(({ cam, i }) => {
      const tile = liveTile(ctx.base(cam), { every: 30, onOpen: () => openCamera(ctx, i), className: cam.kind === 'webcam' ? 'web' : '',
        badge: h('span', { class: `vk-badge ${cam.kind === 'webcam' ? 'web' : ''}` }, String(cam.n || i + 1)),
        caption: h('span', { class: 'vk-tile-title' }, h('strong', {}, cam.title), h('small', {}, [cam.dist_m !== undefined ? km(cam.dist_m) : cam.label, cam.provider].filter(Boolean).join(' · '))) });
      tile.setAttribute('role', 'listitem');
      tile.dataset.cam = cam.id;
      if (ctx.onLong) {
        onLongPress(tile, () => ctx.onLong(cam));
        tile.addEventListener('contextmenu', (event) => { event.preventDefault(); ctx.onLong(cam); });
      }
      return tile;
    }));
    shown += next.length;
    more.hidden = shown >= items.length;
    more.textContent = t('cams.weitereKamerasZeigen', { min: Math.min(WALL_PAGE, items.length - shown) });
  }
  page();
  const head = h('div', { class: 'vk-wall-head' },
    h('small', { class: 'muted' }, t('cams.jedesBildErneuertSich', { itemsCount: items.length, v2: items.length === 1 ? t('cams.livebild') : t('cams.livebilder'), v3: without ? t('cams.ohneBildNurIn', { without }) : '' })),
    items.length > 1 ? h('button', { class: 'btn ghost', type: 'button', onClick: () => openCamera({ ...ctx, slideshow: true }, items[0].i) }, icon('play', 14), t('cams.diashow')) : null);
  return h('div', { class: 'vk-wall-box' }, head, grid, more);
}

function cameraList(result, ctx) {
  const { viewer } = ctx;
  if (!result.cameras.length) {
    return h('div', { class: 'vk-empty' }, icon('cctv', 30), h('h3', {}, t('cams.hierSindKeineOeffentlichen')),
      h('p', { class: 'muted' }, result.mode === 'ort' ? t('cams.denUmkreisUmDen') : t('cams.denUmkreisErweiternOder')));
  }
  return h('div', { class: 'vk-list', role: 'list' }, result.cameras.map((cam, i) => {
    const row = h('button', { class: 'vk-row', type: 'button', role: 'listitem', dataset: { cam: cam.id },
      onClick: () => openCamera(ctx, i),
      onMouseenter: () => viewer?.markPin?.(cam.n), onMouseleave: () => viewer?.markPin?.(0) },
    h('span', { class: `vk-badge ${cam.kind === 'webcam' ? 'web' : ''}` }, String(cam.n)),
    h('span', { class: 'vk-row-text' }, h('strong', {}, cam.title), h('small', {}, [km(cam.dist_m), cam.provider, cam.kind === 'standort' ? t('cams.nurStandort') : cam.subtitle].filter(Boolean).join(' · '))),
    ctx.favs().some((f) => f.id === cam.id) ? h('span', { class: 'vk-star', title: t('cams.gemerkt') }, icon('star', 14)) : null,
    cam.has_video ? icon('play', 15) : null,
    icon(cam.has_image ? 'eye' : cam.kind === 'standort' ? 'target' : 'external', 16));
    return row;
  }));
}

export async function renderVerkehrskameras(main, query) {
  const page = h('div', { class: 'page vk-page' });
  let data = await get('/verkehrskameras');
  const wanted = query.get('suche');
  if (wanted && data.current?.id !== wanted) {
    try { data = { ...data, current: await get(`/verkehrskameras/${encodeURIComponent(wanted)}`) }; } catch { /* gelöscht: letzte Suche zeigen */ }
  }
  let current = data.current;
  let recent = data.recent || [];
  let mode = current?.mode || 'umkreis';
  let radius = current && current.mode === 'umkreis' ? current.radius_m / 1000 : 2;
  let others = current ? Boolean(current.others) : true; // 0.81.0: alle öffentlichen Webcams, nicht nur Verkehr
  let favs = data.favorites || [];
  const askedView = query.get('ansicht');
  let view = VIEWS.some(([id]) => id === askedView) ? askedView : (localStorage.getItem('vk-ansicht') || '3d');
  if (!VIEWS.some(([id]) => id === view)) view = '3d';

  const input = h('input', { type: 'text', name: 'ort', class: 'vk-input', enterkeyhint: 'search', autocomplete: 'address-level2', maxlength: 160,
    placeholder: t('cams.adresseStadtOderDorf'), 'aria-label': t('cams.adresseStadtOderDorf2'), value: query.get('ort') || current?.query || '' });
  const status = h('div', { class: 'vk-status', role: 'status', hidden: true });
  const modeSeg = h('div', { class: 'segmented', role: 'group', 'aria-label': t('cams.gebiet') });
  const radiusRow = h('div', { class: 'vk-radii', role: 'group', 'aria-label': t('cams.umkreis') });
  const othersBox = h('input', { type: 'checkbox', checked: others, onChange: (e) => { others = e.target.checked; } });
  const result = h('div', { class: 'vk-result' });
  const recentRow = h('div', { class: 'vk-recent' });
  const viewSeg = h('div', { class: 'segmented vk-views', role: 'tablist', 'aria-label': t('cams.ansicht') });
  // Schnellwahl (Einstellung „Verkehrskameras: Schnellwahl“)
  const quick = data.quick || [];
  const quickRow = quick.length ? h('div', { class: 'vk-quick', role: 'group', 'aria-label': t('cams.schnellwahl') }, h('small', { class: 'muted' }, t('cams.schnellwahl')),
    quick.map((q) => h('button', { type: 'button', class: 'chip-btn', title: q.modus === 'ort' ? t('cams.ganzerOrt', { ort: q.ort }) : t('cams.umOrt', { km: km(q.radius_km * 1000), ort: q.ort }),
      onClick: () => run(q.ort, q.modus, q.radius_km ?? radius, others) }, icon(q.modus === 'ort' ? 'building' : 'target', 13), q.label_raw || q.label))) : null;

  function drawViews() {
    clear(viewSeg, VIEWS.map(([id, label, ico]) => h('button', { type: 'button', role: 'tab', class: view === id ? 'active' : '', 'aria-selected': String(view === id), dataset: { view: id },
      onClick: () => { view = id; localStorage.setItem('vk-ansicht', id); drawResult(); } }, icon(ico, 14), label,
    id === 'merkliste' && favs.length ? h('span', { class: 'vk-count' }, String(favs.length)) : null)));
  }

  const searchCtx = (viewer = null) => ({ cams: current.cameras, viewer, searchId: current.id,
    base: (cam) => `/api/verkehrskameras/${current.id}/kamera/${encodeURIComponent(cam.id)}`,
    favs: () => favs, onFavs: (list) => { favs = list; drawViews(); if (view !== '3d') drawResult(); else refreshStars(); } });

  const favCtx = () => ({ cams: favs, viewer: null, searchId: '', base: (cam) => `/api/verkehrskameras/merkliste/${encodeURIComponent(cam.fav)}`,
    favs: () => favs, onFavs: (list) => { favs = list; drawViews(); drawResult(); },
    onLong: (cam) => actionSheet({ title: cam.title, actions: [
      { label: t('common.open'), icon: 'eye', run: () => openCamera(favCtx(), favs.indexOf(cam)) },
      ...(cam.page ? [{ label: t('cams.beimAnbieterOeffnen'), icon: 'external', run: () => window.open(cam.page, '_blank', 'noopener') }] : []),
      { label: t('cams.vonDerMerklisteNehmen'), icon: 'trash', danger: true, run: async () => { favs = (await del(`/verkehrskameras/merkliste/${encodeURIComponent(cam.fav)}`)).favorites; drawViews(); drawResult(); } },
    ] }) });

  // Sterne in der Liste nachziehen, ohne die 3D-Ansicht neu zu bauen
  function refreshStars() {
    if (!current) return;
    const side = result.querySelector('.vk-side');
    if (side) clear(side, cameraList(current, { ...searchCtx(result.querySelector('.vk-viewer')) }));
  }

  function drawControls() {
    clear(modeSeg, [['umkreis', t('cams.umkreis'), 'target'], ['ort', t('cams.ganzerOrt2'), 'building']].map(([id, label, ico]) => h('button', {
      type: 'button', class: mode === id ? 'active' : '', 'aria-pressed': String(mode === id), onClick: () => { mode = id; drawControls(); } }, icon(ico, 14), label)));
    radiusRow.hidden = mode !== 'umkreis';
    clear(radiusRow, h('small', { class: 'muted' }, t('cams.umkreis')), RADII.map((r) => h('button', { type: 'button', class: `chip-btn ${Math.abs(r - radius) < 1e-6 ? 'active' : ''}`,
      'aria-pressed': String(Math.abs(r - radius) < 1e-6), onClick: () => { radius = r; drawControls(); } }, km(r * 1000))));
  }

  function drawRecent() {
    const others2 = recent.filter((r) => r.id !== current?.id).slice(0, 7);
    recentRow.hidden = !others2.length;
    clear(recentRow, h('small', { class: 'muted' }, t('cams.zuletzt')), others2.map((r) => {
      const chip = h('button', { type: 'button', class: 'chip-btn', title: t('cams.antippenOeffnetLangeDruecken'),
        onClick: () => choose(r.id) }, icon(r.mode === 'ort' ? 'building' : 'target', 13), `${r.label}${r.mode === 'ort' ? '' : ` · ${km(r.radius_m)}`} · ${r.count}`);
      onLongPress(chip, () => recentSheet(r));
      chip.addEventListener('contextmenu', (event) => { event.preventDefault(); recentSheet(r); });
      return chip;
    }));
  }

  function recentSheet(r) {
    actionSheet({ title: t('cams.kameras2', { label: r.label, count: r.count }), actions: [
      { label: t('common.open'), icon: 'eye', run: () => choose(r.id) },
      { label: t('cams.neuSuchen'), icon: 'refresh', run: () => run(r.query, r.mode, r.radius_m / 1000, r.others) },
      { label: t('cams.ausDerListeEntfernen'), icon: 'trash', danger: true, run: async () => { const left = await del(`/verkehrskameras/${r.id}`); recent = left.recent; drawRecent(); } },
    ] });
  }

  async function choose(id) {
    const out = await put(`/verkehrskameras/${id}`, {});
    current = out.current; recent = out.recent;
    if (view === 'merkliste') view = '3d';
    input.value = current.query; mode = current.mode; others = current.others; othersBox.checked = others;
    if (mode === 'umkreis') radius = current.radius_m / 1000;
    history.replaceState(history.state, '', `#/verkehrskameras?suche=${current.id}`);
    drawControls(); drawResult(); drawRecent();
  }

  async function run(text, runMode = mode, runRadius = radius, runOthers = others) {
    const ort = (text ?? input.value).trim();
    if (!ort || busy) return;
    busy = true;
    page.classList.add('busy');
    status.hidden = false; status.classList.remove('bad');
    clear(status, h('span', { class: 'vk-spin' }), h('span', {}, runMode === 'ort' ? t('cams.searchingIn', { place: ort }) : t('cams.searchingAround', { place: ort })));
    try {
      const out = await post('/verkehrskameras', { ort, modus: runMode, radius_km: runRadius, auch_webcams: runOthers });
      current = out.current; recent = out.recent;
      if (view === 'merkliste') view = '3d';
      mode = current.mode; others = current.others; othersBox.checked = others; input.value = current.query;
      if (mode === 'umkreis') radius = current.radius_m / 1000;
      status.hidden = true;
      history.replaceState(history.state, '', `#/verkehrskameras?suche=${current.id}`);
      drawControls(); drawResult(); drawRecent();
      if (current.area?.note) toast(current.area.note, 'info');
    } catch (error) {
      status.classList.add('bad');
      clear(status, icon('alert', 15), h('span', {}, error.message));
    } finally { busy = false; page.classList.remove('busy'); }
  }

  function stopTiles() { result.querySelectorAll('.vk-tile').forEach((item) => item.stop?.()); }

  function favouritesView() {
    if (!favs.length) {
      return h('div', { class: 'vk-empty glass' }, icon('star', 30), h('h3', {}, t('cams.nochKeineKameraGemerkt')),
        h('p', { class: 'muted' }, t('cams.eineKameraOeffnenUnd')));
    }
    return h('div', { class: 'vk-side-wall' }, h('div', { class: 'vk-summary' }, h('div', {}, h('h2', {}, tn('cams.savedCameras', favs.length)),
      h('small', { class: 'muted' }, t('cams.ausAllenSuchenLange')))), cameraWall(favCtx()));
  }

  function drawResult() {
    stopTiles();
    drawViews();
    if (view === 'merkliste') { clear(result, viewSeg, favouritesView()); return; }
    if (!current) {
      clear(result, favs.length ? viewSeg : null, h('div', { class: 'vk-empty glass' }, icon('cctv', 34), h('h3', {}, t('cams.oeffentlicheVerkehrskamerasFinden')),
        h('p', { class: 'muted' }, t('cams.adresseEingebenUndDen'))));
      return;
    }
    const nextRadius = RADII.find((r) => r * 1000 > current.radius_m + 1);
    const grow = current.mode === 'umkreis' && nextRadius
      ? h('button', { class: 'btn', type: 'button', onClick: () => run(current.query, 'umkreis', nextRadius, current.others) }, icon('plus', 14), t('cams.umkreisAufErweitern', { km: km(nextRadius * 1000) })) : null;
    const whole = current.mode === 'umkreis'
      ? h('button', { class: 'btn ghost', type: 'button', onClick: () => run(current.area?.name || current.query, 'ort', null, current.others) }, icon('building', 14), t('cams.ganzenOrt', { v1: current.area?.name || '' }).trim())
      : h('button', { class: 'btn ghost', type: 'button', onClick: () => run(current.query, 'umkreis', Math.min(50, Math.ceil(current.radius_m / 1000) + 10), current.others) }, icon('plus', 14), t('cams.umgebungDazunehmen'));
    // In Deutschland gibt es kaum offene Verkehrskameras: bei wenigen Treffern die übrigen öffentlichen Webcams anbieten
    const more = !current.others && current.cameras.length < 8
      ? h('button', { class: 'btn ghost vk-more-webcams', type: 'button', onClick: () => run(current.query, current.mode, current.mode === 'umkreis' ? current.radius_m / 1000 : null, true) },
        icon('eye', 14), t('cams.auchAndereWebcamsZeigen')) : null;
    const head = h('div', { class: 'vk-summary' }, h('div', {}, h('h2', {}, summary(current)), h('small', { class: 'muted' }, t('cams.gesucht', { v1: current.area?.label || '', created_at: relTime(current.created_at) }))),
      h('div', { class: 'vk-summary-actions' }, grow, whole, more));
    if (view === 'wand') {
      clear(result, head, viewSeg, cameraWall(searchCtx()), sourceLine(current));
      return;
    }
    const site = current.site;
    const viewer = siteViewer(site, { title: '', insets: { top: 64, bottom: 0 }, groundLabel: t('cams.karte'), startView: { azimuth: -24, elevation: 48, zoom: fitZoom(site) },
      onPin: (n) => { const i = current.cameras.findIndex((c) => c.n === n); if (i >= 0) openCamera(searchCtx(viewer), i); },
      pinTip: (p) => t('cams.kameraAntippenZumOeffnen', { n: p.n, title: p.title, provider: p.provider }) });
    viewer.classList.add('vk-viewer');
    viewer.dataset.noPull = '';
    clear(result, head, viewSeg,
      h('div', { class: 'vk-grid' }, viewer, h('div', { class: 'vk-side glass' }, cameraList(current, searchCtx(viewer)))),
      sourceLine(current));
  }

  const form = h('form', { class: 'vk-form glass', onSubmit: (event) => { event.preventDefault(); input.blur(); run(); } },
    h('div', { class: 'vk-search' }, icon('search', 17), input, h('button', { class: 'btn primary', type: 'submit' }, icon('cctv', 15), t('cams.kamerasZeigen'))),
    h('div', { class: 'vk-options' }, modeSeg, radiusRow,
      h('label', { class: 'vk-check' }, othersBox, h('span', {}, t('cams.auchAndereOeffentlicheWebcams')))),
    status);

  drawControls(); drawResult(); drawRecent();
  clear(main, page);
  page.append(
    h('div', { class: 'page-head' }, h('div', {},
      h('a', { class: 'back', href: '#/start' }, icon('chevron', 14), t('cams.startseite')),
      h('h1', {}, t('cams.verkehrskameras')),
      h('p', { class: 'muted' }, t('cams.alleOeffentlichErreichbarenVerkehrskameras')))),
    form, quickRow, recentRow, result);
  // Von der Startseite mit einer Adresse gekommen: gleich suchen (einmal – danach steht die Suche in der Adresse)
  const fromWidget = query.get('ort');
  if (fromWidget && !wanted) {
    history.replaceState(history.state, '', '#/verkehrskameras');
    run(fromWidget, 'umkreis', 2, true);
  }
  if (askedView) history.replaceState(history.state, '', current ? `#/verkehrskameras?suche=${current.id}` : '#/verkehrskameras');
  return () => stopTiles();
}
