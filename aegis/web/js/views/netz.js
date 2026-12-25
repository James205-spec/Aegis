// Knowledge net (#/netz): everything Ægis remembers and knows as one graph – people, places, topics, companies, databases,
// documents, chats, dossiers – to click through, search, filter and correct. Drawing: js/netzgraph.js, data: aegis/netz.
// #/netz?k=<node id> opens one entry. The list view shows the same without the picture (and for screen readers).
// i18n: all texts from the catalog
import { del, get, patch, post, put } from '../api.js';
import { navigate, state } from '../app.js';
import { lazy, locale, t, tn } from '../i18n.js';
import { onLongPress } from '../native.js';
import { createGraph, DEFAULTS, kindMark } from '../netzgraph.js';
import { actionSheet, clear, confirmDialog, field, h, icon, isoDateLabel, modal, num, promptDialog, toast, whenDropdownsClosed } from '../ui.js';

const MEMORY = ['person', 'thema', 'ort', 'ereignis', 'firma'];
const GROUPS = [...MEMORY, 'datenbank', 'dokument', 'aufnahme', 'chat', 'gruppe', 'akte', 'recherche', 'projekt', 'ki', 'notiz', 'merksatz'];
const HUBS = ['aegis', 'ich'];
const STORE = 'aegis-netz';
const EVERY = 20000;
const kindName = (kind) => t(`netz.kind.${kind}`);
const kindNames = lazy(() => Object.fromEntries(GROUPS.map((kind) => [kind, t(`netz.kinds.${kind}`)])));
const refOf = (node) => (node.id === 'ich' ? 'ich' : node.ref ? node.id : null);

function loadPrefs() {
  try { return { hidden: [], orphans: false, view: 'netz', settings: {}, ...JSON.parse(localStorage.getItem(STORE) || '{}') }; } catch { return { hidden: [], orphans: false, view: 'netz', settings: {} }; }
}

export async function renderNetz(main, query = new URLSearchParams()) {
  const prefs = loadPrefs();
  const save = () => localStorage.setItem(STORE, JSON.stringify(prefs));
  let data = await get('/netz');
  let status = data.status;
  let nodes = new Map();
  let around = new Map();      // node id → [{ id, label, edge }]
  let selected = null;
  let depth = 0;               // 0 = everything, 1–3 = only the surroundings of the selected node
  let panel = null;            // 'node' | 'settings' | null
  let detail = null;
  let graph = null;
  let alive = true;
  let term = '';

  function take(fresh) {
    data = fresh; status = fresh.status;
    nodes = new Map(fresh.nodes.map((n) => [n.id, n]));
    around = new Map(fresh.nodes.map((n) => [n.id, []]));
    fresh.edges.forEach((e) => { around.get(e.a)?.push({ id: e.b, label: e.label || '', edge: e.id }); around.get(e.b)?.push({ id: e.a, label: e.label || '', edge: e.id, back: true }); });
  }
  take(data);

  // --- What is shown ---------------------------------------------------------------------------------------------
  function visible() {
    const hidden = new Set(prefs.hidden);
    let list = data.nodes.filter((n) => !hidden.has(n.kind));
    const kept = new Set(list.map((n) => n.id));
    const alone = (n) => !around.get(n.id).some((o) => kept.has(o.id));
    if (!prefs.orphans) list = list.filter((n) => MEMORY.includes(n.kind) || HUBS.includes(n.kind) || n.kind === 'datenbank' || n.kind === 'gruppe' || n.kind === 'aufnahme' || !alone(n));
    if (depth && selected) {
      const reach = new Set([selected]);
      const shown = new Set(list.map((n) => n.id));
      let edge = [selected];
      for (let i = 0; i < depth; i += 1) {
        // Not through the two hubs: otherwise everything is a neighbour of everything
        edge = edge.filter((id) => id === selected || !HUBS.includes(id)).flatMap((id) => (around.get(id) || []).map((o) => o.id)).filter((id) => shown.has(id) && !reach.has(id));
        edge.forEach((id) => reach.add(id));
      }
      list = list.filter((n) => reach.has(n.id));
    }
    const ids = new Set(list.map((n) => n.id));
    return { nodes: list, edges: data.edges.filter((e) => ids.has(e.a) && ids.has(e.b)) };
  }
  const redraw = () => { if (graph) { const part = visible(); graph.setData(part.nodes, part.edges); graph.select(selected); } drawLegend(); if (prefs.view === 'liste') drawList(); };

  function find(text) {
    const words = text.toLowerCase().split(/\s+/).filter(Boolean);
    if (!words.length) return [];
    const score = (n) => {
      const name = n.name.toLowerCase(); const all = `${name} ${(n.also || []).join(' ').toLowerCase()} ${(n.sub || '').toLowerCase()}`;
      if (!words.every((w) => all.includes(w))) return 0;
      return (name.startsWith(words[0]) ? 4 : words.every((w) => name.includes(w)) ? 2 : 1) + (MEMORY.includes(n.kind) ? 2 : 0) + (n.kind === 'datenbank' ? 1 : 0);
    };
    return data.nodes.map((n) => [score(n), n]).filter(([s]) => s).sort((a, b) => b[0] - a[0] || around.get(b[1].id).length - around.get(a[1].id).length).map(([, n]) => n);
  }

  // --- Frame of the page -------------------------------------------------------------------------------------------
  const subtitle = h('p', { class: 'muted' });
  const notice = h('div', { class: 'nz-notice glass', hidden: true });
  const host = h('div', { class: 'nz-graph', tabindex: '0', role: 'application', 'aria-label': t('netz.graphLabel'), 'data-no-pull': '' });
  const legend = h('div', { class: 'nz-legend', role: 'group', 'aria-label': t('netz.show') });
  const side = h('aside', { class: 'nz-side', hidden: true });
  const dateBox = h('div', { class: 'nz-date', role: 'status', hidden: true });
  const results = h('div', { class: 'nz-results', role: 'listbox', 'aria-label': t('netz.search'), hidden: true });
  const input = h('input', { type: 'search', class: 'nz-input', placeholder: t('netz.search'), 'aria-label': t('netz.search'), autocomplete: 'off', enterkeyhint: 'search', maxlength: 80 });
  const tool = (name, glyph, run) => h('button', { class: 'nz-tool', type: 'button', title: t(`netz.${name}`), 'aria-label': t(`netz.${name}`), dataset: { tool: name }, onClick: run }, icon(glyph, 17));
  const tools = h('div', { class: 'nz-tools' },
    tool('settings', 'sliders', () => (panel === 'settings' ? closePanel() : openSettings())),
    tool('play', 'play', play), tool('fit', 'expand', () => graph?.fit()), tool('zoomIn', 'plus', () => graph?.zoomBy(1.35)), tool('zoomOut', 'minus', () => graph?.zoomBy(0.74)));
  const stage = h('div', { class: 'nz-stage' }, host, h('div', { class: 'nz-search' }, icon('search', 16), input, results), tools, dateBox, legend, side);
  const list = h('div', { class: 'nz-list', hidden: true });
  const views = h('div', { class: 'segmented', role: 'group', 'aria-label': t('netz.view') });
  const page = h('div', { class: 'page wide nz-page' },
    h('div', { class: 'page-head' },
      h('div', {}, h('h1', {}, t('nav.netz')), subtitle),
      h('div', { class: 'nz-actions' }, views,
        h('button', { class: 'btn primary', type: 'button', onClick: () => addNode() }, icon('plus', 15), h('span', {}, t('netz.add'))),
        h('button', { class: 'icon-btn', type: 'button', title: t('netz.more'), 'aria-label': t('netz.more'), onClick: moreMenu }, icon('more', 18)))),
    notice, stage, list);
  clear(main, page);

  function drawHead() {
    const c = status.counts;
    subtitle.textContent = c.nodes ? t('netz.subtitle', { nodes: tn('netz.nEntries', c.nodes, { n: num(c.nodes) }), facts: tn('netz.nFacts', c.facts, { n: num(c.facts) }), links: tn('netz.nLinks', data.edges.length, { n: num(data.edges.length) }) }) : t('netz.subtitleEmpty');
    clear(views, [['netz', 'network'], ['liste', 'list']].map(([id, glyph]) => h('button', { type: 'button', class: prefs.view === id ? 'active' : '', 'aria-pressed': String(prefs.view === id), dataset: { view: id }, onClick: () => { prefs.view = id; save(); showView(); } }, icon(glyph, 14), t(`netz.view.${id}`))));
    drawNotice();
  }

  function drawNotice() {
    const run = status.catching_up;
    const wa = status.whatsapp;
    const rec = status.aufnahmen;
    const hint = (glyph, text, ...rest) => { notice.hidden = false; clear(notice, icon(glyph, 18), h('span', { class: 'nz-notice-text' }, text), ...rest); };
    if (run && status.waiting) hint('pause', t('netz.waiting', { reason: status.waiting }));
    else if (run) {
      const done = Math.max(0, run.total - run.left);
      hint('memory', t('netz.catchingUp', { done: num(done), total: num(run.total) }), h('progress', { max: run.total, value: done, 'aria-label': t('netz.catchUp') }));
    } else if (wa?.run && status.waiting) hint('pause', t('netz.waiting', { reason: status.waiting }));
    else if (wa?.run) {
      const done = wa.run.total - wa.run.left;
      hint('bubbles', t('netz.wa.running', { done: num(done), total: num(wa.run.total) }), h('progress', { max: wa.run.total, value: done, 'aria-label': t('netz.wa.title') }));
    } else if (status.auto && rec?.on && rec.model && rec.left > 2) {
      const total = rec.read + rec.left;
      hint('mic', t('netz.rec.running', { done: num(rec.read), total: num(total) }), h('progress', { max: total, value: rec.read, 'aria-label': t('netz.rec.switch') }));
    } else if (!status.auto) {
      hint('pause', t('netz.autoOff'), h('button', { class: 'btn small primary', type: 'button', onClick: () => setAuto(true) }, t('netz.turnOn')));
    } else if (wa && !wa.on && !prefs.noWhatsapp) {
      hint('bubbles', tn('netz.wa.offer', wa.chats, { n: num(wa.chats), messages: num(wa.messages) }), h('button', { class: 'btn small primary', type: 'button', onClick: () => setWhatsapp(true) }, t('netz.wa.go')),
        h('button', { class: 'icon-btn', type: 'button', 'aria-label': t('common.hide'), title: t('common.hide'), onClick: () => { prefs.noWhatsapp = true; save(); drawNotice(); } }, icon('x', 15)));
    } else if (rec?.on && rec.model && rec.older && !prefs.noRecordings) {
      hint('mic', tn('netz.rec.older', rec.older, { n: num(rec.older) }), h('button', { class: 'btn small primary', type: 'button', onClick: readRecordings }, t('netz.catchUpGo')),
        h('button', { class: 'icon-btn', type: 'button', 'aria-label': t('common.hide'), title: t('common.hide'), onClick: () => { prefs.noRecordings = true; save(); drawNotice(); } }, icon('x', 15)));
    } else if (status.older && !prefs.noOlder) {
      hint('memory', tn('netz.older', status.older, { n: num(status.older) }), h('button', { class: 'btn small primary', type: 'button', title: t('netz.catchUp'), onClick: catchUp }, t('netz.catchUpGo')),
        h('button', { class: 'icon-btn', type: 'button', 'aria-label': t('common.hide'), title: t('common.hide'), onClick: () => { prefs.noOlder = true; save(); drawNotice(); } }, icon('x', 15)));
    } else if (!status.counts.nodes) hint('memory', t('netz.emptyHint'));
    else { notice.hidden = true; clear(notice); }
  }

  function drawLegend() {
    const counts = {};
    data.nodes.forEach((n) => { counts[n.kind] = (counts[n.kind] || 0) + 1; });
    clear(legend, GROUPS.filter((kind) => counts[kind]).map((kind) => {
      const on = !prefs.hidden.includes(kind);
      return h('button', { type: 'button', class: `nz-chip ${on ? '' : 'off'}`, 'aria-pressed': String(on), dataset: { kind }, title: on ? t('netz.hideKind', { kind: kindNames[kind] }) : t('netz.showKind', { kind: kindNames[kind] }),
        onClick: () => { prefs.hidden = on ? [...prefs.hidden, kind] : prefs.hidden.filter((k) => k !== kind); save(); redraw(); } },
      kindMark(kind, 13), h('span', {}, kindNames[kind]), h('b', {}, num(counts[kind])));
    }));
  }

  // --- Search ------------------------------------------------------------------------------------------------------
  function drawResults() {
    const hits = find(term);
    results.hidden = !term;
    graph?.highlight(term ? hits.map((n) => n.id) : null);
    clear(results, hits.slice(0, 7).map((n) => h('button', { type: 'button', role: 'option', class: 'nz-hit', onClick: () => { choose(n.id, true); input.blur(); } },
      kindMark(n.kind, 13), h('span', {}, h('strong', {}, n.name), h('small', {}, n.sub || kindName(n.kind))))),
    term && !hits.length ? h('p', { class: 'muted' }, t('netz.noHit')) : null);
    if (prefs.view === 'liste') drawList();
  }
  input.addEventListener('input', () => { term = input.value.trim(); drawResults(); });
  input.addEventListener('focus', () => { if (term) results.hidden = false; });
  input.addEventListener('keydown', (event) => {
    if (event.key === 'Enter') { const hit = find(term)[0]; if (hit) { choose(hit.id, true); input.blur(); } }
    if (event.key === 'Escape') { input.value = ''; term = ''; drawResults(); }
    if (event.key === 'ArrowDown') { event.preventDefault(); results.querySelector('button')?.focus(); }
  });
  const outside = (event) => { if (!event.target.closest?.('.nz-search')) results.hidden = true; };
  document.addEventListener('pointerdown', outside);

  // --- Choosing ----------------------------------------------------------------------------------------------------
  async function choose(id, center = false) {
    const node = id ? nodes.get(id) : null;
    if (!node) { closePanel(); return; }
    if (prefs.hidden.includes(node.kind)) { prefs.hidden = prefs.hidden.filter((k) => k !== node.kind); save(); }
    const changed = selected !== id;
    selected = id; panel = 'node'; detail = null;
    if (term) { term = ''; input.value = ''; drawResults(); }
    results.hidden = true;
    history.replaceState(history.state, '', `#/netz?k=${encodeURIComponent(id)}`);
    if (depth && changed) redraw(); else if (graph) { const there = visible().nodes.some((n) => n.id === id); if (!there) redraw(); }
    drawSide();
    graph?.select(id, { center: center || covered(id) });
    drawLegend();
    const ref = refOf(node);
    if (ref) {
      try { const loaded = await get(`/netz/knoten/${encodeURIComponent(ref)}`); if (alive && selected === id) { detail = loaded; if (panel === 'node') drawSide(); } } catch (error) { if (error.status !== 404) toast(error.message, 'error'); }
    }
  }
  /** Is this node behind the details (on the phone they cover the lower half) or outside the picture? */
  function covered(id) {
    const at = graph?.where(id); const box = stage.getBoundingClientRect(); const over = side.getBoundingClientRect();
    if (!at || !box.width) return false;
    const phone = over.width > box.width * 0.8;
    return at.x < box.left || at.y < box.top || (phone ? at.y > over.top - 30 : at.x > over.left - 30 || at.y > box.bottom);
  }
  function closePanel() {
    const wide = depth;
    selected = null; panel = null; detail = null; depth = 0; side.hidden = true; stage.classList.remove('with-side'); clear(side);
    history.replaceState(history.state, '', '#/netz');
    if (wide) { redraw(); graph?.fit(); } else graph?.select(null);
  }

  async function reload(keep = true) {
    const fresh = await get('/netz');
    if (!alive) return;
    take(fresh); drawHead(); redraw();
    if (selected && !nodes.has(selected)) closePanel(); else if (keep && selected && panel === 'node') await choose(selected);
  }
  const act = async (job, message = '') => { try { const result = await job(); if (message) toast(message); await reload(); return result; } catch (error) { toast(error.message, 'error'); return null; } };

  // --- Details of one node -------------------------------------------------------------------------------------------
  function sideHead(mark, title, small) {
    return h('header', { class: 'nz-side-head' }, mark, h('div', {}, h('h2', {}, title), small ? h('small', {}, small) : null),
      h('button', { class: 'icon-btn', type: 'button', 'aria-label': t('common.close'), title: t('common.close'), onClick: closePanel }, icon('x', 16)));
  }

  function factRow(fact, node) {
    const menu = () => actionSheet({ title: fact.text, actions: [
      { label: t('netz.editFact'), icon: 'edit', run: () => editText(t('netz.editFact'), fact.text, (text) => act(() => patch(`/netz/fakten/${fact.id}`, { text }))) },
      ...(fact.chat ? [{ label: t('netz.openChat'), icon: 'chat', run: () => navigate(`#/chat/${fact.chat.id}`) }] : []),
      ...(fact.aufnahme ? [{ label: t('netz.rec.open'), icon: 'mic', run: () => navigate(fact.aufnahme.href) }] : []),
      ...(fact.whatsapp ? [{ label: t('netz.contact'), icon: 'bubbles', run: () => navigate(fact.whatsapp.href) }] : []),
      { label: t('netz.deleteFact'), icon: 'trash', danger: true, run: () => act(() => del(`/netz/fakten/${fact.id}`), t('netz.factDeleted')) },
    ] });
    const row = h('li', { class: 'nz-fact', dataset: { fact: fact.id } }, h('div', {}, h('span', {}, fact.text),
      h('small', {}, fact.private ? icon('lock', 11) : null, isoDateLabel(fact.date), fact.origin === 'nutzer' ? ` · ${t('netz.byYou')}` : '',
        fact.chat ? [' · ', h('a', { href: `#/chat/${fact.chat.id}` }, fact.chat.title)] : null,
        fact.whatsapp ? [' · ', h('a', { class: 'nz-from-wa', href: fact.whatsapp.href }, icon('bubbles', 11), t('netz.wa.from', { name: fact.whatsapp.name }))] : null,
        fact.aufnahme ? [' · ', h('a', { class: 'nz-from-wa', href: fact.aufnahme.href }, icon('mic', 11), fact.aufnahme.name || t('rec.untitled'))] : null)),
    h('button', { class: 'icon-btn', type: 'button', 'aria-label': t('netz.factMenu', { name: node.name }), onClick: menu }, icon('more', 16)));
    onLongPress(row, menu);
    return row;
  }

  function factList(facts, node) {
    const box = h('ul', { class: 'nz-facts' }, facts.slice(0, 12).map((f) => factRow(f, node)));
    const rest = facts.slice(12);
    if (rest.length) box.append(h('li', {}, h('button', { type: 'button', class: 'nz-link more', onClick: (event) => event.currentTarget.parentElement.replaceWith(...rest.map((f) => factRow(f, node))) }, t('netz.andMore', { n: num(rest.length) }))));
    return box;
  }

  function links(node) {
    const groups = new Map();
    around.get(node.id).forEach((o) => {
      const other = nodes.get(o.id);
      if (!other || other.kind === 'aegis') return;
      const key = HUBS.includes(other.kind) ? 'ich' : other.kind;
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push({ ...o, other });
    });
    const order = ['ich', ...GROUPS].filter((kind) => groups.has(kind));
    if (!order.length) return h('p', { class: 'muted' }, t('netz.noLinks'));
    return order.map((kind) => {
      const all = groups.get(kind).sort((a, b) => around.get(b.id).length - around.get(a.id).length);
      const chip = ({ other, label, edge }) => {
        const el = h('button', { type: 'button', class: 'nz-link', dataset: { to: other.id }, onClick: () => choose(other.id, true) }, kindMark(other.kind, 12), h('span', {}, other.kind === 'ich' ? t('netz.you') : other.name), label ? h('small', {}, label) : null);
        if (edge) onLongPress(el, () => linkMenu(other, edge));
        if (edge) el.addEventListener('contextmenu', (event) => { event.preventDefault(); linkMenu(other, edge); });
        return el;
      };
      const rest = all.slice(12);
      return h('div', { class: 'nz-links' }, kind === 'ich' ? null : h('h4', {}, kindNames[kind]), h('div', {}, all.slice(0, 12).map(chip),
        rest.length ? h('button', { type: 'button', class: 'nz-link more', onClick: (event) => event.currentTarget.replaceWith(...rest.map(chip)) }, t('netz.andMore', { n: num(rest.length) })) : null));
    });
  }
  const linkMenu = (other, edge) => actionSheet({ title: other.name, actions: [
    { label: t('common.open'), icon: 'network', run: () => choose(other.id, true) },
    { label: t('netz.unlink'), icon: 'trash', danger: true, run: () => act(() => del(`/netz/verbindungen/${edge}`), t('netz.unlinked')) },
  ] });

  function talkAbout(node) {
    const text = node.id === 'ich' ? t('netz.askMe') : node.kind === 'aufnahme' ? t('rec.askText', { title: node.name }) : t('netz.ask', { name: node.name });
    navigate(`#/chat?text=${encodeURIComponent(text)}&senden=1`);
  }

  function drawSide() {
    const node = nodes.get(selected);
    if (!node) return;
    const scroll = side.dataset.node === node.id ? side.scrollTop : 0;
    side.dataset.node = node.id;
    const ref = refOf(node);
    const entry = detail && ref ? detail : null;
    const add = h('form', { class: 'nz-add', onSubmit: (event) => {
      event.preventDefault(); const text = add.querySelector('input').value.trim();
      if (text) act(() => post(`/netz/knoten/${encodeURIComponent(ref)}/fakten`, { text }));
    } }, h('input', { type: 'text', maxlength: 300, placeholder: t('netz.addFact'), 'aria-label': t('netz.addFact') }), h('button', { class: 'icon-btn', type: 'submit', 'aria-label': t('netz.addFact') }, icon('plus', 16)));
    const about = entry?.summary || node.sub;
    clear(side, h('div', { class: 'nz-grab', 'aria-hidden': 'true' }),
      sideHead(kindMark(node.kind, 22), node.name, [kindName(node.kind), entry?.private || node.private ? t('netz.localOnly') : '', node.count ? tn('netz.nDocs', node.count, { n: num(node.count) }) : ''].filter(Boolean).join(' · ')),
      about ? h('p', { class: 'nz-about' }, about) : null,
      entry?.aliases.length ? h('p', { class: 'nz-also muted' }, t('netz.also', { names: entry.aliases.join(', ') })) : null,
      h('div', { class: 'nz-buttons' },
        node.href && node.id !== 'aegis' ? h('a', { class: 'btn small primary', href: node.href }, icon('arrow', 14), t('common.open')) : null,
        node.contact ? h('a', { class: 'btn small', href: node.contact }, icon('bubbles', 14), t('netz.contact')) : null,
        node.folder ? h('a', { class: 'btn small', href: node.folder }, icon('folder', 14), t('rec.title')) : null,
        node.id !== 'aegis' ? h('button', { class: `btn small ${node.href ? '' : 'primary'}`, type: 'button', onClick: () => talkAbout(node) }, icon('chat', 14), t('netz.talk')) : null,
        ref && node.id !== 'ich' ? h('button', { class: 'btn small', type: 'button', 'aria-label': t('netz.moreFor', { name: node.name }), dataset: { more: '' }, onClick: () => nodeMenu(node) }, icon('more', 14)) : null,
        !ref && node.kind === 'person' ? h('button', { class: 'btn small', type: 'button', onClick: () => addNode({ name: node.name, kind: 'person' }) }, icon('memory', 14), t('netz.rememberThis')) : null),
      h('div', { class: 'nz-depth' }, h('span', {}, t('netz.surroundings')), h('div', { class: 'segmented', role: 'group', 'aria-label': t('netz.surroundings') },
        [0, 1, 2, 3].map((step) => h('button', { type: 'button', class: depth === step ? 'active' : '', 'aria-pressed': String(depth === step), dataset: { depth: step }, onClick: () => { depth = step; redraw(); graph?.fit(); drawSide(); } }, step ? String(step) : t('netz.all'))))),
      ref ? h('section', {}, h('h3', {}, t('netz.facts')),
        !entry ? h('p', { class: 'muted' }, t('netz.loading')) : entry.facts.length ? factList(entry.facts, node) : h('p', { class: 'muted' }, t('netz.noFacts')), add) : null,
      h('section', {}, h('h3', {}, t('netz.linkedWith')), links(node),
        ref ? h('button', { class: 'btn small ghost', type: 'button', onClick: () => connect(node) }, icon('plus', 14), t('netz.connect')) : null),
      entry ? h('p', { class: 'nz-since muted' }, t('netz.since', { date: isoDateLabel(entry.since) })) : null);
    side.hidden = false; stage.classList.add('with-side');
    side.scrollTop = scroll;
  }

  function nodeMenu(node) {
    const ref = refOf(node);
    if (!ref || node.id === 'ich') { if (node.id === 'ich') choose(node.id); else sheetFor(node); return; }
    const locked = Boolean(node.private);
    actionSheet({ title: node.name, actions: [
      { label: t('netz.edit'), icon: 'edit', run: () => editNode(node) },
      { label: t('netz.connect'), icon: 'plug', run: () => connect(node) },
      { label: t('netz.merge'), icon: 'layers', run: () => merge(node) },
      ...(node.kind === 'person' ? [{ label: t('netz.gifts'), icon: 'gift', run: () => navigate(`#/weihnachten/geschenke?k=${encodeURIComponent(ref)}`) }] : []),
      { label: locked ? t('netz.unlock') : t('netz.lock'), icon: 'lock', run: () => act(() => patch(`/netz/knoten/${encodeURIComponent(ref)}`, { private: !locked }), locked ? t('netz.unlocked') : t('netz.locked')) },
      { label: t('netz.forget'), icon: 'trash', danger: true, run: () => forget(node) },
    ] });
  }
  const sheetFor = (node) => actionSheet({ title: node.name, actions: [
    ...(node.href && node.id !== 'aegis' ? [{ label: t('common.open'), icon: 'arrow', run: () => navigate(node.href) }] : []),
    { label: t('netz.showDetails'), icon: 'network', run: () => choose(node.id) },
    ...(node.id !== 'aegis' ? [{ label: t('netz.talk'), icon: 'chat', run: () => talkAbout(node) }] : []),
  ] });

  // --- Dialogs -------------------------------------------------------------------------------------------------------
  function editText(title, value, done) {
    const box = h('textarea', { rows: 3, maxlength: 300 }); box.value = value;
    modal({ title, body: h('div', { class: 'form' }, field(t('netz.fact'), box)), actions: [{ label: t('common.cancel') }, { label: t('common.save'), kind: 'primary', run: () => done(box.value.trim()) }] });
    box.focus();
  }
  const kindSelect = (value) => { const el = h('select', {}, MEMORY.map((kind) => h('option', { value: kind }, kindName(kind)))); el.value = value; return el; };

  function addNode(preset = {}) {
    const name = h('input', { type: 'text', maxlength: 80, value: preset.name || '', required: true });
    const kind = kindSelect(preset.kind || 'person');
    const fact = h('textarea', { rows: 2, maxlength: 300 });
    modal({ title: t('netz.addTitle'), body: h('div', { class: 'form' }, field(t('netz.name'), name), field(t('netz.kindLabel'), kind), field(t('netz.fact'), fact, t('netz.factHelp'))),
      actions: [{ label: t('common.cancel') }, { label: t('common.save'), kind: 'primary', run: async () => {
        const made = await post('/netz/knoten', { name: name.value, kind: kind.value, fact: fact.value });
        await reload(false); choose(made.id, true);
      } }] });
    if (!preset.name) name.focus();
  }

  function editNode(node) {
    const name = h('input', { type: 'text', maxlength: 80, value: detail?.name || node.name });
    const kind = kindSelect(node.kind);
    const also = h('input', { type: 'text', maxlength: 300, value: (detail?.aliases || node.also || []).join(', ') });
    const about = h('textarea', { rows: 2, maxlength: 240 }); about.value = detail?.summary ?? node.sub ?? '';
    modal({ title: t('netz.edit'), body: h('div', { class: 'form' }, field(t('netz.name'), name), field(t('netz.kindLabel'), kind), field(t('netz.alsoLabel'), also, t('netz.alsoHelp')), field(t('netz.about'), about)),
      actions: [{ label: t('common.cancel') }, { label: t('common.save'), kind: 'primary', run: async () => {
        await patch(`/netz/knoten/${encodeURIComponent(refOf(node))}`, { name: name.value, kind: kind.value, aliases: also.value.split(',').map((s) => s.trim()).filter(Boolean), summary: about.value });
        await reload();
      } }] });
  }

  /** Picks another remembered entry: a search field with the matches below. */
  function pick(title, node, run, extra = null) {
    const search = h('input', { type: 'search', maxlength: 80, placeholder: t('netz.search'), 'aria-label': t('netz.search') });
    const box = h('div', { class: 'nz-pick' });
    let dialog = null;
    const all = data.nodes.filter((n) => refOf(n) && n.id !== node.id);
    const show = () => {
      const text = search.value.trim();
      const hits = (text ? find(text).filter((n) => all.includes(n)) : all.slice().sort((a, b) => around.get(b.id).length - around.get(a.id).length)).slice(0, 30);
      clear(box, hits.map((n) => h('button', { type: 'button', class: 'nz-hit', onClick: async () => { try { if (await run(n) !== false) dialog.close(); } catch (error) { toast(error.message, 'error'); } } },
        kindMark(n.kind, 13), h('span', {}, h('strong', {}, n.id === 'ich' ? t('netz.you') : n.name), h('small', {}, n.sub || kindName(n.kind))))), hits.length ? null : h('p', { class: 'muted' }, t('netz.noHit')));
    };
    search.addEventListener('input', show); show();
    dialog = modal({ title, body: h('div', { class: 'form' }, extra, search, box), actions: [{ label: t('common.cancel') }] });
  }
  function connect(node) {
    const label = h('input', { type: 'text', maxlength: 60, placeholder: t('netz.relationExample') });
    pick(t('netz.connectTitle', { name: node.id === 'ich' ? t('netz.you') : node.name }), node, async (other) => {
      await post('/netz/verbindungen', { a: node.id, b: other.id, label: label.value.trim() }); await reload();
    }, field(t('netz.relation'), label));
  }
  function merge(node) {
    pick(t('netz.mergeTitle', { name: node.name }), node, async (other) => {
      const made = await post('/netz/zusammenfuehren', { keep: node.id, other: other.id });
      selected = null; await reload(false); choose(made.id, true); toast(t('netz.merged', { name: other.name }));
    }, h('p', { class: 'muted' }, t('netz.mergeHelp')));
  }
  function forget(node) {
    const never = h('input', { type: 'checkbox' });
    modal({ title: t('netz.forgetTitle', { name: node.name }), body: h('div', { class: 'form' }, h('p', { class: 'muted' }, t('netz.forgetText')), h('label', { class: 'nz-check' }, never, h('span', {}, t('netz.never')))),
      actions: [{ label: t('common.cancel') }, { label: t('netz.forget'), kind: 'danger', run: async () => {
        await del(`/netz/knoten/${encodeURIComponent(refOf(node))}${never.checked ? '?block=true' : ''}`);
        closePanel(); await reload(false); toast(t('netz.forgotten', { name: node.name }));
      } }] });
  }

  async function setAuto(on) { try { status = await put('/netz/einstellungen', { auto: on }); drawHead(); if (panel === 'settings') openSettings(); toast(on ? t('netz.autoIsOn') : t('netz.autoIsOff')); } catch (error) { toast(error.message, 'error'); } }
  async function catchUp() {
    if (!await confirmDialog(t('netz.catchUp'), tn('netz.catchUpText', status.older, { n: num(status.older) }), t('netz.catchUpGo'))) return;
    try { status = await post('/netz/nachholen', {}); drawHead(); } catch (error) { toast(error.message, 'error'); }
  }
  /** Reading the WhatsApp chats: asked once with size and cost, afterwards new messages follow by themselves. */
  async function setWhatsapp(on) {
    const wa = status.whatsapp;
    if (on) {
      const cost = !wa.model ? '' : wa.local ? t('netz.wa.local') : t('netz.wa.cost', { euro: Math.max(0.01, wa.cost).toLocaleString(locale(), { style: 'currency', currency: 'EUR' }) });
      const ok = await confirmDialog(t('netz.wa.title'), `${tn('netz.wa.text', wa.chats, { n: num(wa.chats), messages: num(wa.messages) })} ${cost}`, t('netz.wa.go'));
      if (!ok) { if (panel === 'settings') openSettings(); return; }
    }
    try { status = await put('/netz/einstellungen', { whatsapp: on }); toast(on ? t('netz.wa.isOn') : t('netz.wa.isOff')); } catch (error) { toast(error.message, 'error'); }
    drawHead(); if (panel === 'settings') openSettings();
  }
  async function readRecordings() {
    const n = status.aufnahmen.older;
    if (!await confirmDialog(t('netz.rec.readOlder'), tn('netz.rec.olderText', n, { n: num(n) }), t('netz.catchUpGo'))) return;
    try { status = await post('/netz/aufnahmen', {}); drawHead(); } catch (error) { toast(error.message, 'error'); }
  }
  async function setRecordings(on) {
    try { status = await put('/netz/einstellungen', { aufnahmen: on }); toast(on ? t('netz.rec.isOn') : t('netz.rec.isOff')); } catch (error) { toast(error.message, 'error'); }
    drawHead(); if (panel === 'settings') openSettings();
  }
  async function forgetRecordings() {
    if (!await confirmDialog(t('netz.rec.forget'), t('netz.rec.forgetText'), t('netz.forget'))) return;
    await act(() => del('/netz/aufnahmen'), t('netz.rec.forgotten'));
  }
  async function forgetWhatsapp() {
    if (!await confirmDialog(t('netz.wa.forget'), t('netz.wa.forgetText'), t('netz.forget'))) return;
    await act(() => del('/netz/whatsapp'), t('netz.wa.forgotten'));
  }
  function moreMenu() {
    actionSheet({ title: t('nav.netz'), actions: [
      { label: status.auto ? t('netz.turnOff') : t('netz.turnOnLong'), icon: status.auto ? 'pause' : 'play', run: () => setAuto(!status.auto) },
      ...(status.auto && status.older ? [{ label: t('netz.catchUp'), icon: 'memory', run: catchUp }] : []),
      ...(status.whatsapp && status.auto ? [{ label: status.whatsapp.on ? t('netz.wa.stop') : t('netz.wa.title'), icon: 'bubbles', run: () => setWhatsapp(!status.whatsapp.on) }] : []),
      ...(status.auto && status.aufnahmen?.model && status.aufnahmen.older ? [{ label: t('netz.rec.readOlder'), icon: 'mic', run: readRecordings }] : []),
      ...(status.aufnahmen?.read ? [{ label: t('netz.rec.forget'), icon: 'trash', danger: true, run: forgetRecordings }] : []),
      ...(status.whatsapp ? [{ label: t('netz.wa.forget'), icon: 'trash', danger: true, run: forgetWhatsapp }] : []),
      { label: t('netz.clear'), icon: 'trash', danger: true, run: async () => {
        const word = await promptDialog(t('netz.clear'), t('netz.clearConfirm', { word: t('netz.clearWord') }), '', t('netz.clear'));
        if (word === null) return;
        if (word.trim().toLowerCase() !== t('netz.clearWord').toLowerCase()) { toast(t('netz.clearNot')); return; }
        await del('/netz'); closePanel(); await reload(false); toast(t('netz.cleared'));
      } },
    ] });
  }

  // --- Settings of the view, like the panel of Obsidian ----------------------------------------------------------------
  function openSettings() {
    selected = null; detail = null; if (depth) { depth = 0; redraw(); } graph?.select(null); panel = 'settings';
    const values = { ...DEFAULTS, ...prefs.settings };
    const change = (key, value, forces) => { prefs.settings = { ...prefs.settings, [key]: value }; save(); graph?.set({ [key]: value }, forces); };
    const slider = (key, min, max, forces = false) => h('label', { class: 'nz-slider' }, h('span', {}, t(`netz.set.${key}`)),
      h('input', { type: 'range', min, max, step: 0.05, value: values[key], dataset: { set: key }, onInput: (event) => change(key, Number(event.target.value), forces) }));
    const toggle = (label, on, run, key) => h('div', { class: 'nz-switch' }, h('span', { id: `nz-${key}` }, label), h('label', { class: 'switch' }, h('input', { type: 'checkbox', checked: on, 'aria-labelledby': `nz-${key}`, onChange: (event) => run(event.target.checked) }), h('i')));
    clear(side, h('div', { class: 'nz-grab', 'aria-hidden': 'true' }), sideHead(h('span', { class: 'nz-side-icon' }, icon('sliders', 18)), t('netz.settings')),
      h('section', {}, h('h3', {}, t('netz.filter')), toggle(t('netz.orphans'), prefs.orphans, (on) => { prefs.orphans = on; save(); redraw(); }, 'orphans'), h('p', { class: 'muted' }, t('netz.filterHelp'))),
      h('section', {}, h('h3', {}, t('netz.look')), toggle(t('netz.set.arrows'), values.arrows, (on) => change('arrows', on, false), 'arrows'), slider('labels', 0, 2.5), slider('size', 0.5, 2.2), slider('thickness', 0.4, 3)),
      h('section', {}, h('h3', {}, t('netz.forces')), slider('center', 0.1, 4, true), slider('repel', 0.1, 3, true), slider('link', 0.1, 2, true), slider('distance', 0.4, 3, true)),
      h('section', {}, h('h3', {}, t('netz.memory')), toggle(t('netz.auto'), status.auto, setAuto, 'auto'), h('p', { class: 'muted' }, status.here ? t('netz.autoHelp') : t('netz.autoHelpPi')),
        status.whatsapp && status.auto ? [toggle(t('netz.wa.switch'), status.whatsapp.on, setWhatsapp, 'whatsapp'), h('p', { class: 'muted' }, t('netz.wa.help'))] : null,
        status.aufnahmen && status.auto ? [toggle(t('netz.rec.switch'), status.aufnahmen.on, setRecordings, 'aufnahmen'), h('p', { class: 'muted' }, t('netz.rec.help'))] : null),
      h('button', { class: 'btn small', type: 'button', onClick: () => { prefs.settings = {}; prefs.hidden = []; prefs.orphans = false; save(); graph?.set({ ...DEFAULTS }); redraw(); graph?.fit(); openSettings(); } }, icon('refresh', 14), t('netz.reset')));
    side.dataset.node = ''; side.hidden = false; side.scrollTop = 0; stage.classList.add('with-side');
  }

  function play() {
    if (playing) { graph.stop(); return; }
    if (graph?.play(Math.min(18, 6 + data.nodes.length / 40))) { playing = true; markPlay(); } else toast(t('netz.playNothing'));
  }
  let playing = false;
  const markPlay = () => { const button = tools.querySelector('[data-tool="play"]'); clear(button, icon(playing ? 'pause' : 'play', 17)); const label = t(playing ? 'netz.stop' : 'netz.play'); button.title = label; button.setAttribute('aria-label', label); };
  function onFrame(ts, part) {
    if (!ts) { playing = false; dateBox.hidden = true; markPlay(); return; }
    dateBox.hidden = false; dateBox.style.setProperty('--part', part);
    const label = isoDateLabel(new Date(ts * 1000).toISOString().slice(0, 10));
    if (dateBox.textContent !== label) dateBox.textContent = label;
  }

  // --- List ----------------------------------------------------------------------------------------------------------
  function drawList() {
    const hits = term ? new Set(find(term).map((n) => n.id)) : null;
    const rows = (kind) => data.nodes.filter((n) => n.kind === kind && (!hits || hits.has(n.id))).sort((a, b) => around.get(b.id).length - around.get(a.id).length || a.name.localeCompare(b.name));
    const groups = GROUPS.filter((kind) => !prefs.hidden.includes(kind)).map((kind) => [kind, rows(kind)]).filter(([, all]) => all.length);
    const row = (n) => {
      const el = h('button', { type: 'button', class: 'nz-row', dataset: { id: n.id }, onClick: () => { prefs.view = 'netz'; save(); showView(); choose(n.id, true); } }, kindMark(n.kind, 14),
        h('span', { class: 'nz-row-text' }, h('strong', {}, n.name), n.sub ? h('small', {}, n.sub) : null), n.private ? icon('lock', 13) : null, h('span', { class: 'nz-row-n', title: tn('netz.nLinks', around.get(n.id).length, { n: num(around.get(n.id).length) }) }, num(around.get(n.id).length)));
      onLongPress(el, () => nodeMenu(n));
      return el;
    };
    clear(list, h('div', { class: 'nz-list-tools' }, h('div', { class: 'nz-search inline' }, icon('search', 16), listInput)),
      groups.length ? groups.map(([kind, all]) => h('section', { class: 'panel glass' }, h('h3', {}, kindMark(kind, 14), kindNames[kind], h('b', {}, num(all.length))), all.slice(0, 60).map(row),
        all.length > 60 ? h('button', { type: 'button', class: 'btn small ghost', onClick: (event) => event.currentTarget.replaceWith(...all.slice(60).map(row)) }, t('netz.andMore', { n: num(all.length - 60) })) : null))
        : h('p', { class: 'muted' }, term ? t('netz.noHit') : t('netz.emptyHint')));
  }
  const listInput = h('input', { type: 'search', class: 'nz-input', placeholder: t('netz.search'), 'aria-label': t('netz.search'), maxlength: 80 });
  listInput.addEventListener('input', () => { term = listInput.value.trim(); drawList(); listInput.focus(); });

  function showView() {
    const asList = prefs.view === 'liste';
    stage.hidden = asList; list.hidden = !asList; page.classList.toggle('as-list', asList);
    if (asList) { listInput.value = term; drawList(); } else { input.value = term; graph?.highlight(term ? find(term).map((n) => n.id) : null); }
    drawHead();
  }

  // --- Start -----------------------------------------------------------------------------------------------------------
  drawHead(); drawLegend();
  graph = createGraph(host, { settings: prefs.settings, onSelect: (id) => { if (id) choose(id); else if (panel) closePanel(); results.hidden = true; }, onMenu: (id) => nodeMenu(nodes.get(id)), onFrame,
    onOpen: (id) => { const n = nodes.get(id); if (n?.href && n.id !== 'aegis') navigate(n.href); else { depth = depth ? 0 : 1; choose(id).then(() => { redraw(); graph.fit(); drawSide(); }); } },
    // Room for what lies on top of the picture, so that nothing important hides behind it
    padding: () => { const phone = stage.clientWidth < 700; const open = !side.hidden; return { left: 24, right: open && !phone ? side.offsetWidth + 24 : 24, top: 64, bottom: open && phone ? side.offsetHeight + 16 : legend.offsetHeight + 24 }; } });
  host.graph = graph;  // for the automatic tests
  showView();
  const first = visible();
  graph.setData(first.nodes, first.edges);
  const wanted = query.get('k');
  if (wanted && nodes.has(wanted)) choose(wanted, true);

  const timer = setInterval(() => {
    if (document.hidden || !alive) return;
    whenDropdownsClosed(async () => {
      try {
        const fresh = await get('/netz/status');
        if (!alive) return;
        const before = JSON.stringify(status.counts); status = fresh;
        if (JSON.stringify(fresh.counts) !== before && !document.querySelector('.overlay') && !side.contains(document.activeElement) && !playing) await reload(false); else drawHead();
      } catch { /* the next round tries again */ }
    });
  }, EVERY);
  return () => { alive = false; clearInterval(timer); document.removeEventListener('pointerdown', outside); graph.destroy(); };
}
