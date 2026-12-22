// Startseite zum Selbstgestalten (aegis/dashboard.py): Widgets – 3D-Ansichten, Diagramme, Listen – in einem Raster
// mit vier Spalten. „Gestalten“ öffnet den Bearbeiten-Modus: Widgets hinzufügen (Katalog nach Kategorien, mit
// „Neu“), per Griff verschieben, Größe wechseln, entfernen, Vorlagen übernehmen, zurücksetzen. Gespeichert wird je
// Nutzer auf dem Server und gleicht sich auf alle Geräte ab. Inhalte: js/widgets.js, 3D: js/widgets3d.js.
// i18n: all texts from the catalog
import { del, get, put } from '../api.js';
import { state } from '../app.js';
import { actionSheet, clear, confirmDialog, h, icon, modal, toast, whenDropdownsClosed } from '../ui.js';
import { paletteStyle, WIDGET_PALETTES } from '../farben.js';
import { openFarbwelt } from '../farbwahl.js';
import { onLongPress } from '../native.js';
import { RENDER, signature } from '../widgets.js';
import { loadTeamCss } from './team-parts.js';
import { syncAvatarPngs } from './team-plus.js';
import { t } from '../i18n.js';

loadTeamCss();
if (!document.getElementById('start-grid-css')) {
  document.head.append(h('link', { id: 'start-grid-css', rel: 'stylesheet', href: '/static/css/start-grid.css' }));
}

// Zuletzt gezeigte Startseite (nur im Arbeitsspeicher, nie auf dem Gerät): Beim Zurückkehren steht sie sofort da und
// wird im Hintergrund aufgefrischt, statt erst nach allen Abfragen zu erscheinen (2026-11-28).
let memo = null;
const remember = (uid, parts) => { memo = { ...(memo?.uid === uid ? memo : {}), uid, ...parts }; };
const layoutKey = (lay) => JSON.stringify((lay?.items || []).map((i) => [i.id, i.widget, i.size, i.variant, i.color, i.icon]));
// Darstellung eines Widgets, die einen neuen Rahmen braucht (Symbol im Kopf, Farben am Rahmen)
const lookKey = (item) => `${item.icon || ''}|${item.color || ''}`;

const newId = () => Array.from(crypto.getRandomValues(new Uint8Array(4)), (b) => b.toString(16).padStart(2, '0')).join('');

// The server sends the widget catalog in German; names and descriptions come from the language catalog instead
// (unknown or reworded entries are shown as sent). Categories stay German as keys, only their heading is translated.
const catLabel = (cat) => t(`widcat.${String(cat).toLowerCase().replace(/[^a-z0-9]/g, '')}`, null, cat);
function localizeLayout(lay) {
  if (!lay?.catalog) return lay;
  const label = (prefix, key, text) => t(`${prefix}.${key}`, null, text);
  return { ...lay,
    catalog: lay.catalog.map((w) => ({ ...w, title: label('wid', w.id, w.title), description: label('widdesc', w.id, w.description),
      variants: (w.variants || []).map((v) => ({ ...v, label: label('widvar', v.key, v.label) })) })),
    sizes: Object.fromEntries(Object.entries(lay.sizes || {}).map(([k, s]) => [k, { ...s, label: label('widsize', k, s.label) }])),
    colors: (lay.colors || []).map((c) => ({ ...c, label: label('widcolor', c.key, c.label) })),
    presets: (lay.presets || []).map((p) => ({ ...p, label: label('widpreset', p.key, p.label), description: label('widpresetdesc', p.key, p.description) })) };
}

export async function renderStart(main, query = new URLSearchParams()) {
  const page = h('div', { class: 'page wide start' });
  clear(main, page);
  const uid = state.user?.id;
  const cached = memo?.uid === uid && memo.lay ? memo : null;
  // Ohne Zwischenstand: Anordnung und Team gleichzeitig holen (das Team brauchen fast alle Startseiten)
  const teamFirst = cached ? null : get('/team').catch(() => null);
  let lay = cached ? cached.lay : localizeLayout(await get('/start/layout'));
  let items = lay.items;
  let team = cached?.team || null;
  let projects = cached?.projects || [];
  let wdata = { ...(cached?.wdata || {}) };
  let editing = false;
  const frames = new Map(); // item.id → { el, body, sig, widget }

  const byId = () => Object.fromEntries(lay.catalog.map((w) => [w.id, w]));
  const needs = (kind) => items.some((i) => RENDER[i.widget]?.needs === kind);
  const dataKinds = () => [...new Set(items.filter((i) => RENDER[i.widget] && !RENDER[i.widget].needs).map((i) => i.widget))];

  // Jede Quelle zeichnet ihre Widgets, sobald sie da ist – die langsamste hält die anderen nicht auf
  const paint = () => { if (page.isConnected) refreshBodies(); };
  async function load(onlyMissing = false, teamJob = null) {
    const kinds = dataKinds().filter((k) => !onlyMissing || !(k in wdata));
    const jobs = [
      kinds.length ? get(`/start/daten?w=${kinds.join(',')}`).then((d) => { wdata = { ...wdata, ...d }; remember(uid, { wdata }); paint(); }) : null,
      needs('team') && (!onlyMissing || !team) ? (teamJob || get('/team')).then((teamData) => {
        if (!teamData) return;
        team = teamData; remember(uid, { team }); paint(); syncAvatarPngs(teamData.agents);
      }) : null,
      needs('projects') && (!onlyMissing || !projects.length) ? get('/team/projekte?angeheftet=true').then((p) => { projects = p; remember(uid, { projects }); paint(); }).catch(() => {}) : null,
    ];
    await Promise.all(jobs.filter(Boolean));
  }

  // „Lädt …“ gehört zur Signatur: Sonst bliebe ein Widget, dessen Daten leer ankommen, beim Platzhalter stehen
  const loaded = (item) => (RENDER[item.widget]?.needs === 'team' ? !!team : RENDER[item.widget]?.needs ? true : item.widget in wdata);
  const sigOf = (item) => `${loaded(item) ? '' : t('start.laedt')}${item.variant || ''}:${signature(item.widget, ctxFor(item))}`;
  const ctxFor = (item) => ({ item, widget: byId()[item.widget], data: wdata[item.widget] || {}, team, projects, size: item.size });

  function body(item, prev = null) {
    const spec = RENDER[item.widget];
    const ctx = ctxFor(item);
    if (!spec) return h('div', { class: 'wg-empty' }, t('start.unbekanntesWidget'));
    if (ctx.data?.error) return h('div', { class: 'wg-empty' }, icon('alert', 22), h('span', {}, ctx.data.error));
    if (spec.needs === 'team' && !team) return h('div', { class: 'wg-empty wg-loading' }, t('start.laedt2'));
    if (!spec.needs && !(item.widget in wdata)) return h('div', { class: 'wg-empty wg-loading' }, t('start.laedt2'));
    try { return spec.render(ctx, prev); } catch (error) {
      console.warn(t('start.widget'), item.widget, error);
      return h('div', { class: 'wg-empty' }, icon('alert', 22), h('span', {}, t('start.diesesWidgetLiessSich')));
    }
  }

  // --- ein Widget mit Rahmen, Kopf und Werkzeugen für den Bearbeiten-Modus ---
  function frame(item) {
    const meta = byId()[item.widget] || { title: item.widget, icon: 'grid', sizes: [item.size] };
    const spec = RENDER[item.widget] || {};
    const holder = h('div', { class: 'sg-body' });
    const content = body(item);
    holder.append(content);
    const sizeLabel = lay.sizes[item.size]?.label || item.size;
    const sizeBtn = h('button', { class: 'sg-tool sg-size', type: 'button', title: t('start.groesseWechselnJetzt', { sizeLabel }), 'aria-label': t('start.groesseWechselnJetzt2', { sizeLabel }), onClick: () => cycleSize(item) }, icon('resize', 14), h('span', {}, sizeLabel));
    const palette = item.color ? paletteStyle(item.color) : null;
    // Werkzeuge stehen im Bearbeiten-Modus in einer eigenen Zeile über dem Kopf – nie über Titel und Symbol
    // (vorher lagen sie bei kleinen Widgets darüber: „Icons stecken ineinander“, 2026-12-08)
    const el = h('section', { class: `sg-item sg-${item.size} ${spec.space ? 'space' : 'glass'} ${spec.bare ? 'bare' : ''}`, 'data-id': item.id, 'data-widget': item.widget, 'data-variant': item.variant || null, style: palette },
      h('div', { class: 'sg-tools' },
        h('button', { class: 'sg-tool sg-grip', type: 'button', title: t('start.ziehenZumVerschieben'), 'aria-label': t('start.moveWidget', { title: meta.title }) }, icon('menu', 15)),
        h('button', { class: 'sg-tool', type: 'button', title: t('start.nachVorn'), 'aria-label': t('start.nachVorn'), onClick: () => move(item, -1) }, h('span', { class: 'sg-arrow' }, '‹')),
        h('button', { class: 'sg-tool', type: 'button', title: t('start.nachHinten'), 'aria-label': t('start.nachHinten'), onClick: () => move(item, 1) }, h('span', { class: 'sg-arrow' }, '›')),
        meta.sizes.length > 1 ? sizeBtn : null,
        h('button', { class: 'sg-tool sg-look', type: 'button', title: t('start.darstellungDiagrammartFarbeSymbol'), 'aria-label': t('start.darstellungVon', { title: meta.title }), onClick: () => openLook(item) }, icon('palette', 15)),
        h('span', { class: 'sg-tools-gap' }),
        h('button', { class: 'sg-tool danger', type: 'button', title: t('start.entfernen'), 'aria-label': t('start.removeWidget', { title: meta.title }), onClick: () => removeItem(item) }, icon('x', 14))),
      spec.bare ? null : h('header', { class: 'sg-head' }, h('h2', {}, icon(item.icon || meta.icon, 16), h('span', { class: 'sg-title' }, meta.title.replace(' (3D)', ''))),
        spec.link ? h('a', { href: spec.link[1], title: spec.link[0] }, h('span', {}, spec.link[0]), icon('chevron', 12)) : null),
      holder);
    el.querySelector('.sg-grip').addEventListener('pointerdown', (event) => startDrag(event, el));
    // Langes Drücken (Handy): Darstellung ändern oder gestalten – wie bei Listen in der App
    if (!spec.space && !spec.bare) {
      onLongPress(el, (event) => {
        if (editing || event.target.closest?.('a, button, textarea, input')) return;
        actionSheet({ title: meta.title, actions: [
          { label: t('start.darstellungAendern'), icon: 'palette', run: () => openLook(item) },
          { label: t('start.startseiteGestalten'), icon: 'edit', run: () => setEditing(true) },
        ] });
      });
    }
    frames.set(item.id, { el, holder, sig: sigOf(item), widget: item.widget, look: lookKey(item) });
    return el;
  }

  const grid = h('div', { class: 'sg-grid' });
  const bar = h('div', { class: 'sg-bar' });

  function drawGrid() {
    grid.querySelectorAll('.sg-add, .sg-blank').forEach((node) => node.remove());
    const keep = new Map(frames);
    frames.clear();
    const nodes = items.map((item) => {
      const old = keep.get(item.id);
      if (old && old.widget === item.widget && old.look === lookKey(item)) {
        frames.set(item.id, old);
        old.el.className = old.el.className.replace(/sg-(s|m|l|w|xl)\b/, `sg-${item.size}`);
        const label = old.el.querySelector('.sg-size span');
        if (label) label.textContent = lay.sizes[item.size]?.label || item.size;
        return old.el;
      }
      return frame(item);
    });
    // vorhandene Knoten nur umsortieren, damit 3D-Szenen und Eingaben erhalten bleiben
    nodes.forEach((node, i) => { if (grid.children[i] !== node) grid.insertBefore(node, grid.children[i] || null); });
    [...grid.children].forEach((child) => { if (!nodes.includes(child)) child.remove(); });
    if (editing) grid.append(h('button', { class: 'sg-add', type: 'button', onClick: openCatalog }, icon('plus', 22), h('strong', {}, t('start.widgetHinzufuegen')), h('small', {}, t('start.3dAnsichtenDiagrammeListen'))));
    if (!items.length && !editing) {
      grid.append(h('div', { class: 'sg-blank glass' }, icon('grid', 26), h('strong', {}, t('start.deineStartseiteIstLeer')),
        h('button', { class: 'btn primary', type: 'button', onClick: () => setEditing(true) }, icon('edit', 15), t('start.startseiteGestalten'))));
    }
  }

  function refreshBodies() {
    for (const item of items) {
      const f = frames.get(item.id);
      if (!f) continue;
      const sig = sigOf(item);
      if (sig === f.sig) continue;
      f.sig = sig;
      const prev = f.holder.firstElementChild;
      if (prev?.contains(document.activeElement) && document.activeElement.matches('textarea, input')) continue;
      f.holder.replaceChildren(body(item, prev));
    }
  }

  function drawBar() {
    if (!editing) {
      clear(bar, h('div', { class: 'sg-bar-spacer' }),
        // Terminal (2026-12-09) – Shell, SSH-Server und run-Befehle
        h('a', { class: 'btn term-launch', href: '#/terminal', title: t('start.terminalShellSSHServer'), 'aria-label': t('start.terminalOeffnen') },
          h('span', { class: 'term-launch-glyph', 'aria-hidden': 'true' }, '›', h('i')), h('span', { class: 'term-launch-label' }, t('start.terminal'))),
        h('button', { class: 'btn ghost sg-edit', type: 'button', onClick: () => setEditing(true) }, icon('edit', 15), t('start.startseiteGestalten'),
          lay.new_count ? h('span', { class: 'tm-new' }, t('start.newCount', { n: lay.new_count })) : null));
      return;
    }
    clear(bar, h('div', { class: 'sg-bar-text' }, h('strong', {}, t('start.startseiteGestalten')), h('small', {}, t('start.amGriffZiehenZum'))),
      h('div', { class: 'sg-bar-actions' },
        h('button', { class: 'btn', type: 'button', onClick: openCatalog }, icon('plus', 15), t('start.widgetHinzufuegen')),
        h('button', { class: 'btn', type: 'button', onClick: () => openCatalog('vorlagen') }, icon('layers', 15), t('start.vorlagen')),
        h('button', { class: 'btn sg-farben', type: 'button', onClick: openFarbwelt }, icon('palette', 15), t('start.farben')),
        h('button', { class: 'btn ghost', type: 'button', onClick: resetLayout }, icon('refresh', 15), t('start.zuruecksetzen')),
        h('button', { class: 'btn primary sg-done', type: 'button', onClick: () => setEditing(false) }, icon('check', 15), t('common.done'))));
  }

  function setEditing(on) {
    editing = on;
    page.classList.toggle('editing', on);
    drawBar();
    drawGrid();
  }

  // --- speichern (kurz verzögert, damit mehrere Klicks ein Speichern ergeben) ---
  let saveTimer = 0;
  function save() {
    clearTimeout(saveTimer);
    saveTimer = setTimeout(async () => {
      saveTimer = 0;
      try {
        const next = localizeLayout(await put('/start/layout', { items }));
        lay = next;
        remember(uid, { lay });
        // Der Server bereinigt nur (unbekannte Widgets, falsche Größen) – die Reihenfolge bleibt die der Oberfläche
        const ids = next.items.map((i) => i.id).sort().join();
        if (ids !== items.map((i) => i.id).sort().join() && !saveTimer) { items = next.items; drawGrid(); }
        if (!editing) drawBar();
      } catch (error) { toast(error.message, 'error'); }
    }, 350);
  }

  function cycleSize(item) {
    const sizes = byId()[item.widget]?.sizes || [item.size];
    item.size = sizes[(sizes.indexOf(item.size) + 1) % sizes.length];
    drawGrid();
    save();
  }
  function move(item, dir) {
    const i = items.indexOf(item);
    const j = Math.max(0, Math.min(items.length - 1, i + dir));
    if (i === j) return;
    items.splice(i, 1);
    items.splice(j, 0, item);
    drawGrid();
    save();
  }
  function removeItem(item) {
    items = items.filter((i) => i !== item);
    drawGrid();
    save();
  }
  async function addWidget(widgetId) {
    const meta = byId()[widgetId];
    const item = { id: newId(), widget: widgetId, size: meta.default_size };
    items.push(item);
    await load(true);
    drawGrid();
    save();
    frames.get(item.id)?.el.scrollIntoView({ behavior: 'smooth', block: 'center' });
    frames.get(item.id)?.el.classList.add('sg-flash');
    toast(t('start.hinzugefuegt', { title: meta.title }));
  }
  async function takeOver(next) {
    lay = next = localizeLayout(next);
    items = next.items;
    remember(uid, { lay });
    frames.clear();
    grid.replaceChildren();
    wdata = {};
    drawBar();
    drawGrid();
    await load();
  }
  async function resetLayout() {
    if (!(await confirmDialog(t('start.startseiteZuruecksetzen'), t('start.deineAnordnungWirdVerworfen'), t('start.zuruecksetzen')))) return;
    await takeOver(await del('/start/layout'));
    toast(t('start.startseiteZurueckgesetzt'));
  }

  // --- Darstellung: Diagrammart (mit Vorschau-Symbol), Farbe, Symbol – gilt sofort, wird gespeichert ---
  function openLook(item) {
    const meta = byId()[item.widget] || { title: item.widget, icon: 'grid', variants: [] };
    const variants = meta.variants || [];
    const body = h('div', { class: 'sg-look-dialog' });
    const apply = (change) => {
      Object.assign(item, change);
      Object.keys(change).forEach((k) => { if (!change[k]) delete item[k]; });
      drawGrid();
      refreshBodies();
      save();
      draw();
    };
    const choice = (on, attrs, ...kids) => h('button', { type: 'button', role: 'radio', 'aria-checked': String(on), class: on ? 'active' : '', ...attrs }, ...kids);
    const draw = () => {
      const variant = item.variant || variants[0]?.key;
      const color = item.color || 'auto';
      const ico = item.icon || meta.icon;
      clear(body, h('p', { class: 'muted small sg-look-for' }, meta.title.replace(' (3D)', '')),
        variants.length ? h('section', {}, h('h3', {}, t('start.diagrammart')),
          h('div', { class: 'sg-look-variants', role: 'radiogroup', 'aria-label': t('start.diagrammart') }, variants.map((v, i) => choice(v.key === variant,
            { 'data-variant': v.key, onClick: () => apply({ variant: i === 0 ? '' : v.key }) }, icon(`v-${v.key}`, 26), h('span', {}, v.label))))) : null,
        variants.length ? h('section', {}, h('h3', {}, t('start.farbe')),
          h('div', { class: 'sg-look-colors', role: 'radiogroup', 'aria-label': t('start.farbe') }, (lay.colors || []).map((c) => choice(c.key === color,
            { 'data-color': c.key, title: c.label, onClick: () => apply({ color: c.key === 'auto' ? '' : c.key }) },
            h('i', { style: { background: c.key === 'auto' ? 'conic-gradient(var(--series-1) 0 33%, var(--series-2) 0 66%, var(--series-3) 0)' : `conic-gradient(${WIDGET_PALETTES[c.key].slice(0, 4).map((col, k, all) => `${col} 0 ${Math.round(((k + 1) / all.length) * 100)}%`).join(', ')})` } }),
            h('span', {}, c.label))))) : h('p', { class: 'muted small' }, t('start.diesesWidgetHatKeine')),
        h('section', {}, h('h3', {}, t('start.symbol')),
          h('div', { class: 'sg-look-icons', role: 'radiogroup', 'aria-label': t('start.symbol') }, [...new Set([meta.icon, ...(lay.icons || [])])].map((name) => choice(name === ico,
            { 'data-icon': name, title: name, 'aria-label': t('start.symbol2', { name }), onClick: () => apply({ icon: name === meta.icon ? '' : name }) }, icon(name, 20))))),
        h('button', { class: 'link sg-look-farbwelt', type: 'button', onClick: openFarbwelt }, icon('palette', 14), t('start.farbweltDerGanzenOberflaeche')));
    };
    draw();
    modal({ title: t('start.darstellung'), body, sheetClass: 'sg-look-sheet', actions: [{ label: t('common.done'), kind: 'primary' }] });
  }

  // --- Ziehen am Griff: Maus, Stift und Finger ---
  function startDrag(event, el) {
    event.preventDefault();
    // Ereignisse am Fenster: beim Umsortieren wandert der Griff im DOM und verlöre sonst den Zeiger
    el.classList.add('dragging');
    page.classList.add('sorting');
    const onMove = (e) => {
      const over = document.elementFromPoint(e.clientX, e.clientY)?.closest('.sg-item');
      if (!over || over === el || !grid.contains(over)) return;
      const box = over.getBoundingClientRect();
      const sameRow = e.clientY > box.top && e.clientY < box.bottom;
      const after = sameRow ? e.clientX > box.left + box.width / 2 : e.clientY > box.top + box.height / 2;
      const ref = after ? over.nextElementSibling : over;
      if (ref !== el && ref !== el.nextElementSibling) grid.insertBefore(el, ref);
      else if (!after && over.previousElementSibling !== el) grid.insertBefore(el, over);
    };
    const onUp = () => {
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
      window.removeEventListener('pointercancel', onUp);
      el.classList.remove('dragging');
      page.classList.remove('sorting');
      const order = [...grid.querySelectorAll('.sg-item')].map((node) => node.dataset.id);
      const before = items.map((i) => i.id).join();
      items = order.map((id) => items.find((i) => i.id === id)).filter(Boolean);
      if (items.map((i) => i.id).join() !== before) save();
    };
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
    window.addEventListener('pointercancel', onUp);
  }

  // --- Katalog: Kategorien mit Vorschau-Symbol, Größen und „Neu“; Vorlagen ---
  function openCatalog(focus = '') {
    const on = new Set(items.map((i) => i.widget));
    let dialog = null;
    const sizeText = (w) => w.sizes.map((s) => lay.sizes[s]?.label || s).join(' · ');
    const section = (cat) => {
      const list = lay.catalog.filter((w) => w.category === cat);
      if (!list.length) return null;
      return h('section', { class: 'sg-cat' }, h('h3', {}, catLabel(cat)),
        h('div', { class: 'sg-cat-grid' }, list.map((w) => h('article', { class: `sg-card ${RENDER[w.id]?.space ? 'space' : ''}`, 'data-widget': w.id },
          h('div', { class: 'sg-card-top' }, h('span', { class: 'sg-card-ico' }, icon(w.icon, 18)),
            h('strong', {}, w.title), w.new ? h('span', { class: 'tm-new' }, t('start.neu')) : null),
          h('p', {}, w.description),
          h('div', { class: 'sg-card-foot' }, h('small', {}, sizeText(w)),
            h('button', { class: `btn ${on.has(w.id) ? 'ghost' : 'primary'} small`, type: 'button',
              onClick: async () => { dialog.close(); if (!editing) setEditing(true); await addWidget(w.id); } },
            on.has(w.id) ? [icon('check', 13), t('start.nochEinmal')] : [icon('plus', 13), t('start.hinzufuegen')]))))));
    };
    const presets = h('section', { class: 'sg-cat sg-presets' }, h('h3', {}, t('start.vorlagen')),
      h('div', { class: 'sg-cat-grid' }, lay.presets.map((p) => h('button', { class: 'sg-preset', type: 'button', 'data-preset': p.key,
        onClick: async () => {
          dialog.close();
          await takeOver(await put('/start/layout', { preset: p.key }));
          toast(t('start.vorlageUebernommen', { label: p.label }));
        } }, h('strong', {}, p.label), h('small', {}, p.description)))));
    const content = h('div', { class: 'sg-catalog' }, focus === 'vorlagen' ? [presets, lay.categories.map(section)] : [lay.categories.map(section), presets]);
    dialog = modal({ title: focus === 'vorlagen' ? t('start.vorlagenWidgets') : t('start.widgetHinzufuegen'), body: content, wide: true });
  }

  page.append(bar, grid);
  drawBar();
  drawGrid();
  if (query?.get?.('gestalten')) setEditing(true); // Link aus dem Chat: „Startseite gestalten“
  remember(uid, { lay });
  if (cached) {
    // Sofort das Gemerkte, dann nebenher auffrischen: andere Anordnung (anderes Gerät) übernehmen, Daten nachziehen
    get('/start/layout').then(localizeLayout).then((next) => {
      if (!page.isConnected || editing || saveTimer) return;
      const changed = layoutKey(next) !== layoutKey(lay);
      lay = next;
      remember(uid, { lay });
      if (changed) { items = next.items; drawGrid(); }
      drawBar();
      return load();
    }).catch(() => {});
  } else {
    await load(false, teamFirst);
  }

  // Ein Widget hat selbst neue Daten geholt (z. B. „Adresse in 3D“ nach dem Bauen) → sofort zeigen
  const onWidgetData = (event) => {
    if (!page.isConnected) return;
    wdata = { ...wdata, [event.detail.widget]: event.detail.data };
    remember(uid, { wdata }); refreshBodies();
  };
  window.addEventListener('aegis:widget-data', onWidgetData);

  const timer = setInterval(() => {
    if (!page.isConnected || document.visibilityState !== 'visible' || page.classList.contains('sorting')) return;
    if (document.activeElement?.closest?.('.start-ask')) return;
    whenDropdownsClosed(async () => {
      try {
        await load();
        if (page.isConnected) refreshBodies();
      } catch { /* nächster Versuch */ }
    });
  }, 15000);
  return () => { clearInterval(timer); clearTimeout(saveTimer); window.removeEventListener('aegis:widget-data', onWidgetData); };
}
