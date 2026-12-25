// Topics of the recordings page (#/aufnahmen/thema/<id>): recordings about the same project in one folder, their thoughts as a mind
// map, next steps for the task board. Server: aegis/plaud/themen.py.
// i18n: all texts from the catalog
import { del, get, patch, post } from '../api.js';
import { t, tn } from '../i18n.js';
import { actionSheet, clear, confirmDialog, field, h, icon, modal, toast } from '../ui.js';
import { KINDS, busy, clock, dayLabel, drawNet, kindName, length, taskRow } from './aufnahmen-teile.js';

const NS = 'http://www.w3.org/2000/svg';

// --- Folders on the page with all recordings -------------------------------------------------------------------------------
export function topicCards(topics) {
  return h('ul', { class: 'topic-cards' }, topics.map((topic) => h('li', {}, h('a', { class: 'topic-card glass', href: `#/aufnahmen/thema/${topic.id}`, dataset: { topic: topic.id } },
    h('span', { class: 'topic-folder', 'aria-hidden': 'true' }, icon('folder', 20)),
    h('strong', {}, topic.name),
    topic.stand ? h('p', {}, topic.stand) : null,
    h('small', {}, [tn('topic.recordings', topic.recordings), topic.steps ? tn('topic.steps', topic.steps) : ''].filter(Boolean).join(' · '))))));
}

function nameDialog(title, value, run) {
  const input = h('input', { type: 'text', maxlength: 80, value, placeholder: t('topic.namePlaceholder'), required: true });
  modal({ title, body: field(t('topic.name'), input), actions: [{ label: t('common.cancel') }, { label: t('common.save'), kind: 'primary', run: () => {
    if (!input.value.trim()) throw new Error(t('topic.nameMissing'));
    return run(input.value.trim());
  } }] });
  requestAnimationFrame(() => input.focus());
}

/** Which topic a recording belongs to: open it, choose another one, make a new one, take it out. */
export async function topicSheet(rec, done) {
  const topics = await get('/aufnahmen/themen');
  const put = async (body) => { try { await post(`/aufnahmen/${rec.id}/thema`, body); toast(t('topic.moved')); await done(); } catch (error) { toast(error.message, 'error'); } };
  actionSheet({ title: t('topic.choose'), actions: [
    ...(rec.topic_id ? [{ label: t('topic.open', { name: rec.topic }), icon: 'external', run: () => { window.location.hash = `#/aufnahmen/thema/${rec.topic_id}`; } }] : []),
    ...topics.filter((topic) => topic.id !== rec.topic_id).slice(0, 12).map((topic) => ({ label: topic.name, icon: 'folder', run: () => put({ thema: topic.id }) })),
    { label: t('topic.new'), icon: 'plus', run: () => nameDialog(t('topic.new'), '', (name) => put({ neu: name })) },
    ...(rec.topic_id ? [{ label: t('topic.takeOut'), icon: 'x', danger: true, run: () => put({ thema: '' }) }] : []),
  ] });
}

/** Tick the recordings that belong to a topic. */
async function pickDialog(topic, done) {
  const { items } = await get('/aufnahmen?limit=100');
  const inside = new Set(topic.recordings.map((rec) => rec.id));
  const known = new Map([...topic.recordings, ...items.filter((rec) => rec.status === 'fertig')].map((rec) => [rec.id, rec]));
  const boxes = [...known.values()].map((rec) => h('label', { class: 'topic-pick' }, h('input', { type: 'checkbox', value: rec.id, checked: inside.has(rec.id) }),
    h('span', {}, h('strong', {}, rec.title || t('rec.untitled')), h('small', {}, [rec.kind ? kindName(rec.kind) : '', rec.started_at ? dayLabel(rec.started_at) : '', rec.topic && !inside.has(rec.id) ? t('topic.now', { name: rec.topic }) : ''].filter(Boolean).join(' · ')))));
  const list = h('div', { class: 'topic-picks' }, boxes);
  modal({ title: t('topic.pick'), body: list, actions: [{ label: t('common.cancel') }, { label: t('common.save'), kind: 'primary', run: async () => {
    const wanted = new Set([...list.querySelectorAll('input:checked')].map((box) => box.value));
    for (const id of known.keys()) if (wanted.has(id) !== inside.has(id)) await post(`/aufnahmen/${id}/thema`, { thema: wanted.has(id) ? topic.id : '' });
    await done();
  } }] });
}

// --- Mind map --------------------------------------------------------------------------------------------------------------
/** The topic in the middle, its branches left and right (on the phone below each other), every thought a link to its place in the
 *  recording. The texts are normal page content, so they can be read out and selected; only the lines are drawn. */
function mindMap(topic) {
  const kinds = new Map(topic.recordings.map((rec) => [rec.id, rec]));
  const leaf = (point) => {
    const rec = kinds.get(point.r) || {};
    return h('li', {}, h('a', { class: 'map-leaf', href: `#/aufnahmen/${point.r}?t=${point.s || 0}`, title: `„${point.q}“ (${rec.title || t('rec.untitled')}, ${clock(point.s || 0)})` },
      h('span', { class: `k-${rec.kind || 'none'}`, 'aria-hidden': 'true' }, icon(KINDS[rec.kind] || 'mic', 13)), h('span', {}, point.t)));
  };
  const branches = topic.aeste.map((branch, i) => ({ title: branch.titel, points: branch.punkte, color: `var(--series-${[1, 3, 5, 2, 4, 6, 1][i % 7]})` }));
  if (topic.offen.length) branches.push({ title: t('topic.open_questions'), points: topic.offen, color: 'var(--warn)', open: true });
  // Both sides about equally tall: the next branch goes where there is less so far
  const sides = [[], []];
  const tall = [0, 0];
  const size = (branch) => 1 + branch.points.reduce((sum, point) => sum + 1 + point.t.length / 40, 0);
  for (const branch of branches) { const side = tall[1] <= tall[0] ? 1 : 0; sides[side].push(branch); tall[side] += size(branch); }
  const lines = document.createElementNS(NS, 'svg');
  lines.setAttribute('class', 'map-lines');
  lines.setAttribute('aria-hidden', 'true');
  const core = h('div', { class: 'map-core' }, icon('folder', 18), h('strong', {}, topic.name));
  const column = (list, side) => h('div', { class: `map-side ${side}` }, list.map((branch) => h('section', { class: `map-branch ${branch.open ? 'open' : ''}`, style: `--branch: ${branch.color}` }, h('h3', {}, branch.title), h('ul', {}, branch.points.map(leaf)))));
  const map = h('div', { class: 'map' }, lines, column(sides[0], 'left'), core, column(sides[1], 'right'));

  function draw() {
    const box = map.getBoundingClientRect();
    if (!box.width) return;
    const scale = box.width / map.offsetWidth || 1; // the page may be enlarged on big monitors
    const at = (el) => { const r = el.getBoundingClientRect(); return { l: (r.left - box.left) / scale, r: (r.right - box.left) / scale, t: (r.top - box.top) / scale, b: (r.bottom - box.top) / scale, x: ((r.left + r.right) / 2 - box.left) / scale, y: ((r.top + r.bottom) / 2 - box.top) / scale }; };
    const wide = getComputedStyle(map).getPropertyValue('--map-wide').trim() === '1';
    const middle = at(core);
    const paths = [];
    const line = (d, color, width) => {
      const path = document.createElementNS(NS, 'path');
      path.setAttribute('d', d); path.setAttribute('stroke-width', width); path.style.stroke = color;
      paths.push(path);
    };
    for (const branch of map.querySelectorAll('.map-branch')) {
      const color = getComputedStyle(branch).getPropertyValue('--branch');
      const head = at(branch.querySelector('h3'));
      const left = Boolean(branch.closest('.left'));
      if (wide) {
        const [from, to] = left ? [middle.l, head.r] : [middle.r, head.l];
        const half = (from + to) / 2;
        line(`M${from} ${middle.y}C${half} ${middle.y} ${half} ${head.y} ${to} ${head.y}`, color, 3);
      } else line(`M${middle.l + 18} ${middle.b}V${head.y - 12}q0 12 12 12H${head.l}`, 'var(--border-strong, var(--text-3))', 2);
      for (const item of branch.querySelectorAll('.map-leaf')) {
        const end = at(item);
        if (wide) {
          const [from, to] = left ? [head.l, end.r] : [head.r, end.l];
          const half = (from + to) / 2;
          line(`M${from} ${head.y}C${half} ${head.y} ${half} ${end.y} ${to} ${end.y}`, color, 1.5);
        } else line(`M${head.l + 14} ${head.b}V${end.y - 8}q0 8 8 8H${end.l}`, color, 1.5);
      }
    }
    lines.setAttribute('viewBox', `0 0 ${box.width / scale} ${box.height / scale}`);
    lines.replaceChildren(...paths);
  }
  const watch = new ResizeObserver(draw);
  // The titles too: when the font arrives they change their width, but the map does not
  for (const el of [map, core, ...map.querySelectorAll('h3')]) watch.observe(el);
  document.fonts?.ready.then(draw);
  return { el: map, stop: () => watch.disconnect() };
}

// --- One topic -------------------------------------------------------------------------------------------------------------
export async function renderThema(main, id) {
  let topic = await get(`/aufnahmen/themen/${encodeURIComponent(id)}`);
  let stopMap = () => {};
  const base = `/aufnahmen/themen/${encodeURIComponent(topic.id)}`;
  const heading = h('h1', {}, topic.name);
  const facts = h('p', { class: 'muted' });
  const stand = h('section', { class: 'panel glass topic-stand' });
  const mapPanel = h('section', { class: 'panel glass topic-map' });
  const net = h('section', { class: 'panel glass rec-net' });
  const steps = h('section', { class: 'panel glass rec-tasks' });
  const tasks = h('section', { class: 'panel glass rec-tasks' });
  const list = h('section', { class: 'panel glass topic-recordings' });
  const reload = async () => { topic = await get(base); draw(); };

  const orderNow = async (button) => {
    if (button) await busy(button, async () => { topic = await post(`${base}/ordnen`); draw(); });
    else { toast(t('topic.ordering')); try { topic = await post(`${base}/ordnen`); draw(); } catch (error) { toast(error.message, 'error'); } }
  };
  function stepRow(step) {
    const set = async (status) => { await patch(`${base}/schritte/${step.id}`, { status }); await reload(); };
    const board = h('button', { class: 'btn small', type: 'button', onClick: async () => { if (await busy(board, () => post(`${base}/board`, { schritt: step.id }))) { toast(t('rec.onBoard')); await reload(); } } }, icon('tasks', 14), t('rec.toBoard'));
    const open = step.status === 'offen';
    const from = topic.recordings.find((rec) => rec.id === step.r);
    return h('li', { class: `rec-task is-${step.todo_id ? 'board' : step.status}`, dataset: { step: step.id } },
      step.todo_id ? h('span', { class: 'rec-check on-board', 'aria-hidden': 'true' }, icon('tasks', 13)) : h('button', { class: 'rec-check', type: 'button', role: 'checkbox', 'aria-checked': String(!open), 'aria-label': t('rec.markDone', { title: step.t }), onClick: () => set(open ? 'erledigt' : 'offen').catch((e) => toast(e.message, 'error')) }, open ? null : icon('check', 14)),
      h('div', {}, h('strong', {}, step.t), step.q ? h('q', {}, step.q) : null, from ? h('a', { href: `#/aufnahmen/${from.id}?t=${step.s || 0}` }, icon('mic', 12), from.title || t('rec.untitled'), ` · ${clock(step.s || 0)}`) : null),
      step.todo_id ? h('a', { class: 'btn small ghost', href: `#/aufgaben?aufgabe=${step.todo_id}` }, t('rec.isOnBoard')) : open ? board : null);
  }
  function draw() {
    heading.textContent = topic.name;
    const seconds = topic.recordings.reduce((sum, rec) => sum + rec.seconds, 0);
    const latest = topic.recordings[0]?.started_at;
    facts.textContent = [tn('topic.recordings', topic.recordings.length), seconds ? length(seconds) : '', latest ? t('topic.latest', { day: dayLabel(latest) }) : ''].filter(Boolean).join(' · ');
    const sort = h('button', { class: `btn ${topic.stand ? 'small' : 'primary'}`, type: 'button', onClick: () => orderNow(sort) }, icon('spark', 15), t(topic.stand ? 'topic.orderAgain' : 'topic.order'));
    stand.hidden = !topic.recordings.length;
    clear(stand, topic.stand ? h('p', {}, topic.stand) : h('p', { class: 'muted' }, t('topic.notOrdered')), !topic.fresh || !topic.stand ? h('div', { class: 'rec-actions' }, topic.stand ? h('small', { class: 'muted' }, t('topic.stale')) : null, sort) : null);

    stopMap();
    mapPanel.hidden = !topic.aeste.length;
    if (topic.aeste.length) {
      const map = mindMap(topic);
      stopMap = map.stop;
      clear(mapPanel, h('h2', { class: 'sr-only' }, t('topic.map')), map.el);
    }

    // The topic itself stands in the net under the same name: that is the entry to open, not one more chip
    const itself = topic.netz.items.find((item) => item.kind === 'thema' && item.name.toLowerCase() === topic.name.toLowerCase());
    drawNet(net, { ...topic.netz, items: topic.netz.items.filter((item) => item !== itself) }, itself?.id || `rt:${topic.id}`);

    const shown = topic.schritte.filter((step) => step.status !== 'verworfen');
    const open = shown.filter((step) => step.status === 'offen').length;
    const all = h('button', { class: 'btn small', type: 'button', onClick: async () => { if (await busy(all, () => post(`${base}/board`, {}))) { toast(t('rec.onBoard')); await reload(); } } }, icon('tasks', 14), t('rec.allToBoard'));
    steps.hidden = !shown.length;
    clear(steps, h('h2', {}, icon('spark', 17), t('topic.nextSteps'), h('small', {}, t('topic.suggested'))), h('ul', {}, shown.map(stepRow)), open > 1 ? h('div', { class: 'rec-actions' }, all) : null);

    const kept = topic.tasks.filter((task) => task.status !== 'verworfen');
    tasks.hidden = !kept.length;
    clear(tasks, h('h2', {}, icon('tasks', 17), t('topic.tasks')), h('ul', {}, kept.map((task) => taskRow(task, reload, { from: true }))));

    clear(list, h('h2', {}, icon('mic', 17), t('rec.title')), topic.recordings.length ? h('div', {}, topic.recordings.map((rec) => h('a', { class: 'rec-row', href: `#/aufnahmen/${rec.id}` },
      h('span', { class: `rec-kind k-${rec.kind || 'none'}`, 'aria-hidden': 'true' }, icon(KINDS[rec.kind] || 'mic', 17)),
      h('div', {}, h('strong', {}, rec.title || t('rec.untitled')), h('small', {}, [rec.kind ? kindName(rec.kind) : '', rec.started_at ? dayLabel(rec.started_at) : '', length(rec.seconds)].filter(Boolean).join(' · '))), icon('chevron', 15)))) : h('p', { class: 'muted' }, t('topic.empty')),
    h('div', { class: 'rec-actions' }, h('button', { class: 'btn small', type: 'button', onClick: () => pickDialog(topic, reload).catch((e) => toast(e.message, 'error')) }, icon('plus', 14), t('topic.pick'))));
  }
  const dissolve = async () => { if (await confirmDialog(t('topic.dissolve'), t('topic.dissolveText', { name: topic.name }))) { await del(base); window.location.hash = '#/aufnahmen'; } };
  const menu = h('button', { class: 'icon-btn', type: 'button', 'aria-label': t('topic.actions'), onClick: () => actionSheet({ title: topic.name, actions: [
    { label: t('topic.rename'), icon: 'edit', run: () => nameDialog(t('topic.rename'), topic.name, async (name) => { await patch(base, { name }); await reload(); }) },
    { label: t('topic.pick'), icon: 'plus', run: () => pickDialog(topic, reload) },
    ...(topic.recordings.length ? [{ label: t('topic.orderAgain'), icon: 'spark', run: () => orderNow() }] : []),
    ...(topic.stand ? [{ label: t('topic.pdf'), icon: 'download', run: () => { h('a', { href: `/api${base}/pdf`, download: '' }).click(); } }] : []),
    { label: t('topic.dissolve'), icon: 'trash', danger: true, run: dissolve }] }) }, icon('more', 18));
  clear(main, h('div', { class: 'page rec topic' }, h('a', { class: 'back', href: '#/aufnahmen' }, icon('chevron', 14), t('rec.title')),
    h('div', { class: 'page-head' }, h('div', {}, heading, facts), h('div', { class: 'rec-head' },
      topic.recordings.length ? h('a', { class: 'btn', href: `#/chat?text=${encodeURIComponent(t('topic.askText', { name: topic.name }))}` }, icon('chat', 16), t('rec.ask')) : null, menu)),
    stand, mapPanel, net, h('div', { class: 'topic-cols' }, h('div', {}, steps, tasks), list)));
  draw();
  return () => stopMap();
}
