// Shared parts of the recordings pages (views/aufnahmen.js, views/themen.js).
// i18n: all texts from the catalog
import { patch, post } from '../api.js';
import { locale, t } from '../i18n.js';
import { onLongPress } from '../native.js';
import { kindMark } from '../netzgraph.js';
import { actionSheet, clear, h, icon, isoDateLabel, toast } from '../ui.js';

export const clock = (ms) => {
  const s = Math.floor(ms / 1000);
  const two = (n) => String(n).padStart(2, '0');
  return s >= 3600 ? `${Math.floor(s / 3600)}:${two(Math.floor(s / 60) % 60)}:${two(s % 60)}` : `${two(Math.floor(s / 60))}:${two(s % 60)}`;
};
export const length = (seconds) => (seconds >= 5400 ? t('rec.hours', { n: (seconds / 3600).toLocaleString(locale(), { maximumFractionDigits: 1 }) }) : t('rec.minutes', { n: Math.max(1, Math.round(seconds / 60)) }));
export const time = (ts) => new Date(ts * 1000).toLocaleTimeString(locale(), { hour: '2-digit', minute: '2-digit' });
export function dayLabel(ts) {
  const date = new Date(ts * 1000);
  const midnight = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const days = Math.round((midnight(new Date()) - midnight(date)) / 86400000);
  if (days === 0 || days === 1) return t(days ? 'rec.yesterday' : 'rec.today');
  return date.toLocaleDateString(locale(), { weekday: 'long', day: 'numeric', month: 'long', ...(date.getFullYear() === new Date().getFullYear() ? {} : { year: 'numeric' }) });
}
// The kinds of recordings (server: aegis/plaud/arten.py) and what each of them turns into
export const KINDS = { todo: 'tasks', anruf: 'call', besprechung: 'users', notiz: 'bulb' };
export const kindName = (kind) => t(`rec.kind.${kind}`);
export async function busy(button, run) {
  button.disabled = true; button.classList.add('busy');
  try { return await run(); } catch (error) { toast(error.message, 'error'); return null; } finally { button.disabled = false; button.classList.remove('busy'); }
}

// --- Knowledge net ---------------------------------------------------------------------------------------------------------
/** People, places and topics Ægis has learned from a recording or a topic, each a link into the net. ``node``: the entry to open there. */
export function drawNet(panel, net, node) {
  panel.hidden = !net.items.length && !net.left;
  clear(panel, h('h2', {}, icon('network', 17), t('rec.net'), net.items.length ? h('a', { class: 'btn small ghost', href: `#/netz?k=${encodeURIComponent(node)}` }, t('rec.netShow')) : null),
    net.items.length ? h('div', { class: 'rec-net-links' }, net.items.slice(0, 24).map((item) => h('a', { class: 'nz-link', href: `#/netz?k=${encodeURIComponent(item.id)}`, dataset: { kind: item.kind }, title: t(`netz.kind.${item.kind}`) },
      kindMark(item.kind, 12), h('span', {}, item.name)))) : null,
    net.left ? h('p', { class: 'muted' }, t('rec.netWaiting')) : null);
}

// --- Tasks -----------------------------------------------------------------------------------------------------------------
export function taskRow(task, changed, { from = false, jump = null } = {}) {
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
