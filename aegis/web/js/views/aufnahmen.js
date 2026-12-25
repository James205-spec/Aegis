// Recordings from a Plaud recorder (#/aufnahmen, #/aufnahmen/<id>): connect, list, transcript with sound, tasks.
// Server: aegis/plaud.
// i18n: all texts from the catalog
import { del, get, patch, post } from '../api.js';
import { locale, t, tn } from '../i18n.js';
import { onLongPress } from '../native.js';
import { actionSheet, clear, confirmDialog, field, h, icon, isoDateLabel, markdown, modal, relTime, toast, whenDropdownsClosed } from '../ui.js';

const clock = (ms) => {
  const s = Math.floor(ms / 1000);
  const two = (n) => String(n).padStart(2, '0');
  return s >= 3600 ? `${Math.floor(s / 3600)}:${two(Math.floor(s / 60) % 60)}:${two(s % 60)}` : `${two(Math.floor(s / 60))}:${two(s % 60)}`;
};
const length = (seconds) => (seconds >= 5400 ? t('rec.hours', { n: (seconds / 3600).toLocaleString(locale(), { maximumFractionDigits: 1 }) }) : t('rec.minutes', { n: Math.max(1, Math.round(seconds / 60)) }));
const time = (ts) => new Date(ts * 1000).toLocaleTimeString(locale(), { hour: '2-digit', minute: '2-digit' });
function dayLabel(ts) {
  const date = new Date(ts * 1000);
  const midnight = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const days = Math.round((midnight(new Date()) - midnight(date)) / 86400000);
  if (days === 0 || days === 1) return t(days ? 'rec.yesterday' : 'rec.today');
  return date.toLocaleDateString(locale(), { weekday: 'long', day: 'numeric', month: 'long', ...(date.getFullYear() === new Date().getFullYear() ? {} : { year: 'numeric' }) });
}
// The kinds of recordings (server: aegis/plaud/arten.py) and what each of them turns into
const KINDS = { todo: 'tasks', anruf: 'call', besprechung: 'users', notiz: 'bulb' };
const kindName = (kind) => t(`rec.kind.${kind}`);
/** The user corrects the kind; Ægis then reads the recording again. "run" gets the changed recording. */
const kindSheet = (rec, run) => actionSheet({ title: t('rec.kindTitle'), actions: Object.entries(KINDS).map(([kind, symbol]) => ({
  label: rec.kind === kind ? t('rec.kindNow', { kind: kindName(kind) }) : kindName(kind), icon: symbol, run: () => (rec.kind === kind ? null : run(kind)) })) });
async function changeKind(rec, kind) {
  toast(t('rec.readingAgain'));
  const next = await post(`/aufnahmen/${rec.id}/art`, { art: kind });
  if (next.problem) toast(next.problem, 'error');
  return next;
}
async function busy(button, run) {
  button.disabled = true; button.classList.add('busy');
  try { return await run(); } catch (error) { toast(error.message, 'error'); return null; } finally { button.disabled = false; button.classList.remove('busy'); }
}

export async function renderAufnahmen(main, parts = [], query = new URLSearchParams()) {
  return parts[0] ? recording(main, parts[0], query) : overview(main);
}

// --- Connecting ------------------------------------------------------------------------------------------------------------
/** Plaud's page opens in the browser. The address is fetched first, so that the button is a real link: opened later by a
 *  script, a phone would block the window. */
async function connectDialog(view, done) {
  let asked = null;
  const go = h('a', { class: 'btn primary rec-go', target: '_blank', rel: 'noopener noreferrer', 'aria-disabled': 'true' }, icon('external', 16), t('rec.toPlaud'));
  const address = h('input', { type: 'url', maxlength: 4000, autocomplete: 'off', placeholder: 'http://…code=…' });
  const take = h('button', { class: 'btn', type: 'button' }, t('rec.takeAddress'));
  const paste = h('div', { class: 'rec-paste' }, field(t('rec.address'), address), take);
  const more = h('details', {}, h('summary', {}, t('rec.notBack')), h('p', { class: 'muted' }, t('rec.notBackText')), paste);
  const copyStep = h('li', { hidden: true }, h('div', {}, h('strong', {}, t('rec.stepCopy')), h('p', { class: 'muted' }, t('rec.stepCopyText'))));
  const status = h('p', { class: 'rec-wait muted', role: 'status', hidden: true }, t('rec.waiting'));
  let timer = 0;
  const dialog = modal({
    title: t('rec.connect'), onClose: () => clearInterval(timer),
    body: h('div', { class: 'rec-connect' },
      h('ol', { class: 'rec-steps' },
        h('li', {}, h('div', {}, h('strong', {}, t('rec.stepCloud')), h('p', { class: 'muted' }, t('rec.stepCloudText')))),
        h('li', {}, h('div', {}, h('strong', {}, t('rec.stepSignIn')), h('p', { class: 'muted' }, t('rec.stepSignInText')), go)), copyStep),
      status, more,
      h('p', { class: 'note' }, icon('shield', 14), h('span', {}, view.ai ? t('rec.privacyAi', { model: view.model }) : t('rec.privacy')))),
  });
  const finished = (next) => { dialog.close(); toast(t('rec.connected')); done(next); };
  go.addEventListener('click', (event) => {
    if (!asked) { event.preventDefault(); return; }
    status.hidden = false;
    if (timer) return;
    timer = setInterval(async () => {
      try { const next = await get('/aufnahmen/stand'); if (next.connected && next.connected_at !== view.connected_at) finished(next); } catch { /* next time */ }
    }, 2000);
  });
  take.addEventListener('click', async () => { const next = await busy(take, () => post('/aufnahmen/plaud/adresse', { address: address.value })); if (next) finished(next); });
  try {
    asked = await post('/aufnahmen/plaud/verbinden', { origin: window.location.origin });
    go.href = asked.url; go.removeAttribute('aria-disabled');
    if (asked.kopieren) { copyStep.hidden = false; copyStep.firstChild.append(paste); more.remove(); }
  } catch (error) { dialog.close(); toast(error.message, 'error'); }
}

function disconnectDialog(done) {
  const all = h('input', { type: 'checkbox' });
  modal({
    title: t('rec.disconnectTitle'),
    body: h('div', { class: 'rec-connect' }, h('p', { class: 'muted' }, t('rec.disconnectText')), h('label', { class: 'rec-switch' }, h('span', {}, t('rec.disconnectAll')), h('span', { class: 'switch' }, all, h('i')))),
    actions: [{ label: t('common.cancel') }, { label: t('rec.disconnect'), kind: 'danger', run: async () => done(await del(`/aufnahmen/plaud?aufnahmen=${all.checked}`)) }],
  });
}

// --- Tasks -----------------------------------------------------------------------------------------------------------------
function taskRow(task, changed, { from = false, jump = null } = {}) {
  const mark = async (status) => { await patch(`/aufnahmen/aufgaben/${task.id}`, { status }); await changed(); };
  const board = h('button', { class: 'btn small', type: 'button', onClick: async () => { if (await busy(board, () => post(`/aufnahmen/aufgaben/${task.id}/board`))) { toast(t('rec.onBoard')); await changed(); } } }, icon('tasks', 14), t('rec.toBoard'));
  const open = task.status === 'offen';
  const place = jump ? h('button', { class: 'rec-time', type: 'button', 'aria-label': t('rec.jumpTo', { time: clock(task.at_ms) }), onClick: () => jump(task.at_ms) }, clock(task.at_ms)) : null;
  const el = h('li', { class: `rec-task is-${task.todo_id ? 'board' : task.status}`, dataset: { task: task.id } },
    task.todo_id ? h('span', { class: 'rec-check on-board', 'aria-hidden': 'true' }, icon('tasks', 13)) : h('button', { class: 'rec-check', type: 'button', role: 'checkbox', 'aria-checked': String(!open), 'aria-label': t('rec.markDone', { title: task.title }), onClick: () => mark(open ? 'erledigt' : 'offen').catch((e) => toast(e.message, 'error')) }, open ? null : icon('check', 14)),
    h('div', {}, h('strong', {}, task.title),
      h('small', {}, [task.person, task.due_date ? t('rec.due', { date: isoDateLabel(task.due_date) }) : ''].filter(Boolean).join(' · ')),
      task.quote ? h('q', {}, task.quote) : null,
      from ? h('a', { href: `#/aufnahmen/${task.recording_id}?t=${task.at_ms}` }, icon('mic', 12), task.recording || t('rec.untitled'), ` · ${clock(task.at_ms)}`) : place),
    task.todo_id ? h('a', { class: 'btn small ghost', href: `#/aufgaben?aufgabe=${task.todo_id}` }, t('rec.isOnBoard')) : open ? board : null);
  if (open) onLongPress(el, () => actionSheet({ title: task.title, actions: [{ label: t('rec.discard'), icon: 'x', run: () => mark('verworfen') }] }));
  return el;
}

// --- List ------------------------------------------------------------------------------------------------------------------
async function overview(main) {
  let [view, page, open] = await Promise.all([get('/aufnahmen/stand'), get('/aufnahmen'), get('/aufnahmen/aufgaben')]);
  let search = '';
  let kind = '';
  const address = (offset = 0) => `/aufnahmen?q=${encodeURIComponent(search)}&art=${kind}&offset=${offset}`;
  let round = 0;
  const strip = h('section', { class: 'rec-strip' });
  const tasks = h('section', { class: 'panel glass rec-tasks' });
  const list = h('div', { class: 'rec-list' });
  const input = h('input', { type: 'search', placeholder: t('rec.search'), 'aria-label': t('rec.search'), maxlength: 200 });
  const find = h('label', { class: 'rec-search' }, icon('search', 16), input);
  const filter = h('div', { class: 'segmented rec-filter', role: 'radiogroup', 'aria-label': t('rec.kindTitle') });
  const body = h('div', { class: 'rec-body' });

  const reload = async () => { [view, page, open] = await Promise.all([get('/aufnahmen/stand'), get(address()), get('/aufnahmen/aufgaben')]); draw(); };
  const connect = () => connectDialog(view, reload);
  const fetchNow = h('button', { class: 'btn small', type: 'button', 'aria-label': t('rec.fetch'), onClick: async () => { if (await busy(fetchNow, () => post('/aufnahmen/abrufen'))) { view.running = true; drawStrip(); } } }, icon('refresh', 14), h('span', {}, t('rec.fetch')));
  const menu = h('button', { class: 'icon-btn', type: 'button', 'aria-label': t('rec.connection'), onClick: () => actionSheet({ title: t('rec.connection'), actions: [
    { label: t('rec.reconnect'), icon: 'refresh', run: connect }, { label: t('rec.disconnect'), icon: 'plug', danger: true, run: () => disconnectDialog(reload) }] }) }, icon('more', 18));

  function drawStrip() {
    const says = !view.connected ? t('rec.off') : view.sign_in ? t('rec.signInAgain') : view.running ? (view.total ? t('rec.reading', { n: view.done + 1, total: view.total }) : t('rec.looking'))
      : view.error || [view.last_run ? t('rec.lastRun', { when: relTime(view.last_run) }) : '', view.here ? '' : t('rec.otherDevice', { device: view.device })].filter(Boolean).join(' · ');
    const bad = view.connected && (view.sign_in || (view.error && !view.running));
    clear(strip, h('span', { class: `rec-dot ${bad ? 'bad' : view.running ? 'busy' : view.connected ? 'ok' : ''}`, 'aria-hidden': 'true' }),
      h('p', { role: 'status' }, h('strong', {}, view.label || 'Plaud'), h('span', {}, says)),
      !view.connected || view.sign_in ? h('button', { class: 'btn small primary', type: 'button', onClick: connect }, t(view.connected ? 'rec.reconnect' : 'rec.connect')) : view.here && !view.running ? fetchNow : null,
      view.connected ? menu : null);
  }
  function drawTasks() {
    tasks.hidden = !open.items.length || Boolean(search) || Boolean(kind);
    clear(tasks, h('h2', {}, icon('tasks', 17), t('rec.openTasks'), h('small', {}, String(view.stats.open_tasks))), h('ul', {}, open.items.slice(0, 4).map((task) => taskRow(task, reload, { from: true }))),
      open.items.length > 4 ? h('details', {}, h('summary', {}, tn('rec.moreTasks', open.items.length - 4)), h('ul', {}, open.items.slice(4).map((task) => taskRow(task, reload, { from: true })))) : null);
  }
  function drawFilter() {
    const there = view.stats.kinds || {};
    filter.hidden = !Object.keys(there).length;
    clear(filter, ['', ...Object.keys(KINDS)].filter((k) => !k || there[k] || k === kind).map((k) => h('button', { type: 'button', role: 'radio', 'aria-checked': String(k === kind), class: k === kind ? 'active' : '', dataset: { kind: k },
      onClick: async () => { kind = k; drawFilter(); await load(); } }, k ? icon(KINDS[k], 14) : null, k ? t(`rec.kinds.${k}`) : t('rec.all'))));
  }
  async function load() {
    round += 1;
    const mine = round;
    try { const found = await get(address()); if (mine === round) { page = found; drawTasks(); drawList(); } } catch (error) { toast(error.message, 'error'); }
  }
  const remove = async (rec) => { if (await confirmDialog(t('rec.deleteTitle'), t('rec.deleteText', { title: rec.title || t('rec.untitled') }))) { try { await del(`/aufnahmen/${rec.id}`); await reload(); } catch (error) { toast(error.message, 'error'); } } };
  function row(rec) {
    const facts = [rec.kind ? kindName(rec.kind) : '', rec.started_at ? time(rec.started_at) : '', length(rec.seconds), rec.marks ? tn('rec.marks', rec.marks) : ''].filter(Boolean).join(' · ');
    const el = h('a', { class: `rec-row ${rec.seen || rec.status !== 'fertig' ? '' : 'new'}`, href: `#/aufnahmen/${rec.id}`, dataset: { recording: rec.id } },
      h('span', { class: `rec-kind k-${rec.kind || 'none'}`, title: rec.kind ? kindName(rec.kind) : null, 'aria-hidden': 'true' }, icon(KINDS[rec.kind] || 'mic', 17)),
      h('div', {}, h('strong', {}, rec.title || t('rec.untitled')), rec.status === 'fertig' ? (rec.preview ? h('p', {}, rec.preview) : null) : h('p', { class: 'rec-pending' }, icon('clock', 13), t(rec.status === 'wartet' ? 'rec.pending' : 'rec.never')), h('small', {}, facts)),
      rec.open_tasks ? h('span', { class: 'chip' }, tn('rec.tasks', rec.open_tasks)) : null, icon('chevron', 15));
    onLongPress(el, () => actionSheet({ title: rec.title || t('rec.untitled'), actions: [
      ...(rec.status === 'fertig' ? [{ label: t('rec.kindChange'), icon: 'edit', run: () => kindSheet(rec, async (next) => { await changeKind(rec, next); await reload(); }) }] : []),
      { label: t('common.delete'), icon: 'trash', danger: true, run: () => remove(rec) }] }));
    return el;
  }
  function drawList() {
    const groups = new Map();
    for (const rec of page.items) { const key = rec.started_at ? dayLabel(rec.started_at) : t('rec.noDate'); groups.set(key, [...(groups.get(key) || []), rec]); }
    const next = h('button', { class: 'btn', type: 'button', onClick: async () => {
      const wanted = `${search}/${kind}`;
      const add = await busy(next, () => get(address(page.items.length)));
      if (add && wanted === `${search}/${kind}`) { page = { total: add.total, items: [...page.items, ...add.items] }; drawList(); }
    } }, t('rec.more'));
    clear(list, [...groups].map(([day, rows]) => h('section', {}, h('h2', {}, day), h('div', { class: 'panel glass rec-rows' }, rows.map(row)))),
      page.items.length < page.total ? next : null, page.items.length ? null : h('p', { class: 'muted rec-none' }, t(search || kind ? 'rec.nothing' : view.running ? 'rec.looking' : 'rec.none')));
  }
  function draw() {
    if (!view.connected && !view.stats.total) {
      clear(body, h('div', { class: 'empty glass rec-empty' }, icon('mic', 34), h('h2', {}, t('rec.emptyTitle')), h('p', { class: 'muted' }, t('rec.emptyText')),
        h('button', { class: 'btn primary', type: 'button', onClick: connect }, icon('plug', 16), t('rec.connect')), h('p', { class: 'note' }, icon('info', 14), h('span', {}, t('rec.consent')))));
      return;
    }
    drawStrip(); drawTasks(); drawFilter(); drawList();
    if (strip.parentNode !== body) clear(body, strip, tasks, h('div', { class: 'rec-tools' }, find, filter), list);
  }
  let typing = 0;
  input.addEventListener('input', () => { clearTimeout(typing); typing = setTimeout(() => { search = input.value.trim(); load(); }, 250); });
  draw();
  clear(main, h('div', { class: 'page rec' }, h('div', { class: 'page-head' }, h('div', {}, h('h1', {}, t('rec.title')), h('p', { class: 'muted' }, t('rec.lead')))), body));
  const refresh = async () => {
    if (document.hidden || !view.connected) return;
    try {
      const before = `${view.stats.total}/${view.stats.waiting}/${view.stats.open_tasks}/${view.running}`;
      const next = await get('/aufnahmen/stand');
      const same = before === `${next.stats.total}/${next.stats.waiting}/${next.stats.open_tasks}/${next.running}`;
      view = next;
      whenDropdownsClosed(() => { if (same || page.items.length > 40) drawStrip(); else reload().catch(() => {}); });
    } catch { /* next time */ }
  };
  // Quickly while a run is going on, otherwise once a minute
  let ticks = 0;
  const timer = setInterval(() => { ticks += 1; if (view.running || ticks % 20 === 0) refresh(); }, 3000);
  return () => { clearInterval(timer); clearTimeout(typing); };
}

// --- One recording ---------------------------------------------------------------------------------------------------------
/** Neighbouring lines of the same speaker become one turn; every line keeps its own time. */
function turns(segments) {
  const out = [];
  for (const seg of segments) {
    const last = out.at(-1);
    if (last && last.who === seg.w && last.lines.length < 12) last.lines.push(seg); else out.push({ who: seg.w, lines: [seg] });
  }
  return out;
}

async function recording(main, id, query) {
  let [rec, view] = await Promise.all([get(`/aufnahmen/${encodeURIComponent(id)}`), get('/aufnahmen/stand')]);
  const title = rec.title || t('rec.untitled');
  const canPlay = view.connected && view.here && !view.sign_in;
  const audio = canPlay ? h('audio', { controls: true, preload: 'none', src: `/api/aufnahmen/${rec.id}/ton`, 'aria-label': t('rec.sound') }) : null;
  const speakers = [...new Set(rec.segments.map((s) => s.w).filter(Boolean))];
  const lines = [];
  const timed = rec.segments.some((s) => s.s > 0);

  const play = (ms) => {
    if (!audio) return;
    const go = () => { audio.currentTime = ms / 1000; };
    if (audio.readyState) go(); else audio.addEventListener('loadedmetadata', go, { once: true });
    audio.play().catch(() => {});
  };
  const show = (ms, smooth = true) => {
    const line = [...lines].reverse().find((l) => l.ms <= ms) || lines[0];
    if (!line) return;
    line.el.scrollIntoView({ block: 'center', behavior: smooth && !window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'smooth' : 'auto' });
    line.el.classList.remove('hit'); void line.el.offsetWidth; line.el.classList.add('hit');
  };
  const jump = (ms) => { show(ms); play(ms); };

  const kindBar = h('div', { class: 'rec-kindbar' });
  const report = h('section', { class: 'panel glass rec-report' });
  const summary = h('section', { class: 'panel glass rec-summary' });
  const tasks = h('section', { class: 'panel glass rec-tasks' });
  const text = h('section', { class: 'panel glass rec-text' });
  const update = (next) => { rec = next; draw(); main.querySelector('.rec-cols')?.classList.remove('single'); };
  const changed = async () => update(await get(`/aufnahmen/${rec.id}`));

  function draw() {
    const change = h('button', { class: `chip rec-kindchip k-${rec.kind || 'none'}`, type: 'button', 'aria-label': rec.kind ? t('rec.kindIs', { kind: kindName(rec.kind) }) : t('rec.kindChoose'),
      onClick: () => kindSheet(rec, async (kind) => { const next = await busy(change, () => changeKind(rec, kind)); if (next) update(next); }) }, icon(KINDS[rec.kind] || 'mic', 14), rec.kind ? kindName(rec.kind) : t('rec.kindChoose'), icon('chevron', 12));
    kindBar.hidden = rec.status !== 'fertig';
    clear(kindBar, change, rec.kind_by === 'nutzer' ? h('small', {}, t('rec.kindByYou')) : rec.kind_why ? h('small', {}, rec.kind_why) : null);

    const { worum = '', mit: people = [], teile = [] } = rec.report;
    const made = Boolean(worum || teile.length);
    report.hidden = !made;
    clear(report, h('h2', {}, icon(KINDS[rec.kind] || 'doc', 17), made ? t(`rec.result.${rec.kind}`) : '',
      h('a', { class: 'btn small', href: `/api/aufnahmen/${rec.id}/pdf`, download: '' }, icon('download', 14), 'PDF')),
    people.length ? h('p', { class: 'rec-with' }, icon('users', 14), people.join(', ')) : null, worum ? h('p', {}, worum) : null,
    teile.map((part) => [h('h3', {}, t(`rec.part.${part.art}`)), h('ul', { class: `rec-points p-${part.art}` }, part.punkte.map((point) => h('li', {}, h('span', {}, point.t),
      point.s !== undefined && timed ? h('button', { class: 'rec-time', type: 'button', 'aria-label': t('rec.jumpTo', { time: clock(point.s) }), onClick: () => jump(point.s) }, clock(point.s)) : null)))]));

    // Plaud's own summary steps back behind the call note or the minutes; one Ægis wrote only repeats them
    summary.hidden = !rec.summary || (made && Boolean(rec.summary_by)) || (rec.kind === 'todo' && Boolean(rec.summary_by));
    const by = h('small', {}, rec.summary_by ? t('rec.byAegis', { model: rec.summary_by }) : t('rec.byPlaud'));
    const words = h('div', { class: 'md', html: markdown(rec.summary) });
    clear(summary, made ? h('details', {}, h('summary', {}, icon('doc', 17), t('rec.summary'), by), words) : [h('h2', {}, icon('doc', 17), t('rec.summary'), by), words]);
    const search = h('button', { class: 'btn small', type: 'button', onClick: async () => { const next = await busy(search, () => post(`/aufnahmen/${rec.id}/auswerten`)); if (next) update(next); } }, icon('spark', 14), t(rec.analysed ? 'rec.analyseAgain' : 'rec.analyse'));
    tasks.hidden = !rec.segments.length;
    const todo = rec.kind === 'todo';
    const all = h('button', { class: 'btn small', type: 'button', onClick: async () => { if (await busy(all, () => post(`/aufnahmen/${rec.id}/board`))) { toast(t('rec.onBoard')); await changed(); } } }, icon('tasks', 14), t('rec.allToBoard'));
    const list = (items) => h('ul', {}, items.map((task) => taskRow(task, changed, { jump: timed ? jump : null })));
    const mine = rec.tasks.filter((task) => task.mine);
    const others = rec.tasks.filter((task) => !task.mine);
    clear(tasks, h('h2', {}, icon('tasks', 17), t(todo ? 'rec.kind.todo' : 'rec.tasksTitle')),
      !rec.tasks.length ? h('p', { class: 'muted' }, t(rec.analysed ? 'rec.noTasks' : 'rec.notAnalysed'))
        : todo || !mine.length || !others.length ? list(rec.tasks) : [h('h3', {}, t('rec.forYou')), list(mine), h('h3', {}, t('rec.forOthers')), list(others)],
      h('div', { class: 'rec-actions' }, rec.open_tasks > 1 && (todo || !others.length) ? all : null, search));
    lines.length = 0;
    const line = (seg) => {
      const el = h('p', {}, timed ? h('button', { class: 'rec-time', type: 'button', disabled: !audio, 'aria-label': t('rec.playFrom', { time: clock(seg.s) }), onClick: () => jump(seg.s) }, clock(seg.s)) : null, h('span', {}, seg.t));
      lines.push({ ms: seg.s, el });
      return el;
    };
    if (rec.segments.length) {
      clear(text, h('h2', {}, icon('letter', 17), t('rec.transcript')),
        rec.marks.length ? h('div', { class: 'rec-marks' }, rec.marks.map((m) => h('button', { class: 'chip', type: 'button', onClick: () => jump(m.s) }, icon('star', 12), clock(m.s), m.t ? ` ${m.t}` : ''))) : null,
        turns(rec.segments).map((turn) => h('div', { class: 'rec-turn', style: turn.who ? `--who: var(--series-${(speakers.indexOf(turn.who) % 6) + 1})` : null }, turn.who ? h('h3', {}, turn.who) : null, turn.lines.map(line))));
      return;
    }
    const write = h('button', { class: 'btn primary', type: 'button', onClick: async () => { const next = await busy(write, () => post(`/aufnahmen/${rec.id}/verschriften`)); if (next) update(next); } }, icon('letter', 16), t('rec.transcribe'));
    clear(text, h('h2', {}, icon('letter', 17), t('rec.transcript')), h('p', { class: 'muted' }, t(rec.status === 'ohne_text' ? 'rec.noTranscript' : rec.status === 'wartet' ? 'rec.waitTranscript' : 'rec.summaryOnly')), canPlay ? h('div', { class: 'rec-actions' }, write) : null);
  }
  const toKnowledge = async () => {
    const bases = await get('/kb');
    if (!bases.length) { toast(t('rec.noBases'), 'error'); return; }
    const which = h('select', {}, bases.map((kb) => h('option', { value: kb.id }, kb.name)));
    modal({ title: t('rec.toKnowledge'), body: h('div', { class: 'rec-connect' }, h('p', { class: 'muted' }, t('rec.toKnowledgeText')), field(t('rec.base'), which)),
      actions: [{ label: t('common.cancel') }, { label: t('rec.file'), kind: 'primary', run: async () => { const made = await post(`/aufnahmen/${rec.id}/wissen`, { kb_id: which.value }); toast(t('rec.filed', { base: made.kb_name })); } }] });
  };
  const remove = async () => { if (await confirmDialog(t('rec.deleteTitle'), t('rec.deleteText', { title }))) { await del(`/aufnahmen/${rec.id}`); window.location.hash = '#/aufnahmen'; } };
  const menu = h('button', { class: 'icon-btn', type: 'button', 'aria-label': t('rec.actions'), onClick: () => actionSheet({ title, actions: [
    ...(rec.segments.length || rec.summary ? [{ label: t('rec.toKnowledge'), icon: 'book', run: toKnowledge }, { label: t('rec.download'), icon: 'download', run: () => { h('a', { href: `/api/aufnahmen/${rec.id}/text`, download: '' }).click(); } }] : []),
    { label: t('common.delete'), icon: 'trash', danger: true, run: remove }] }) }, icon('more', 18));
  const facts = [rec.started_at ? `${dayLabel(rec.started_at)}, ${time(rec.started_at)}` : '', length(rec.seconds), speakers.length > 1 ? tn('rec.speakers', speakers.length) : ''].filter(Boolean).join(' · ');
  draw();
  clear(main, h('div', { class: 'page rec rec-one' }, h('a', { class: 'back', href: '#/aufnahmen' }, icon('chevron', 14), t('rec.title')),
    h('div', { class: 'page-head' }, h('div', {}, h('h1', {}, title), h('p', { class: 'muted' }, facts), kindBar), h('div', { class: 'rec-head' },
      rec.segments.length ? h('a', { class: 'btn', href: `#/chat?text=${encodeURIComponent(t('rec.askText', { title }))}` }, icon('chat', 16), t('rec.ask')) : null, menu)),
    audio ? h('div', { class: 'rec-player' }, audio) : null,
    h('div', { class: `rec-cols ${rec.segments.length || rec.summary ? '' : 'single'}` }, h('div', {}, report, tasks, summary), text)));
  audio?.addEventListener('error', () => { if (audio.networkState === HTMLMediaElement.NETWORK_NO_SOURCE) toast(t('rec.noSound'), 'error'); });
  audio?.addEventListener('timeupdate', () => {
    const now = audio.currentTime * 1000;
    let at = -1;
    for (let i = 0; i < lines.length && lines[i].ms <= now; i += 1) at = i;
    lines.forEach((l, i) => { if (l.el.classList.contains('now') !== (i === at)) l.el.classList.toggle('now', i === at); });
  });
  if (query.get('t')) requestAnimationFrame(() => show(Number(query.get('t')) || 0, false));
  return () => { audio?.pause(); audio?.removeAttribute('src'); };
}
