// E-Mails: Ægis liest Mails vom Mac oder PC (Apple Mail, Thunderbird, Outlook, Eingangsordner) und teilt sie in
// Rechnungen und Aufgaben auf. Reiter: Überblick · Posteingang · Rechnungen · Aufgaben · Entwürfe · Quellen.
// Posteingang mit Ansichten, Postfächern und Lesebereich; Antworten und neue Mails lässt man vorformulieren
// (views/mail-entwurf.js) – gesendet wird nur nach Freigabe im eigenen Mailprogramm.
// i18n: all texts from the catalog
import { del, get, patch, post } from '../api.js';
import { clear, confirmDialog, h, icon, isoDateLabel, relTime, toast, whenDropdownsClosed } from '../ui.js';
import { composer, renderDraft, renderDrafts, renderNew, replyBox } from './mail-entwurf.js';
import { lazy, locale, t, tn } from '../i18n.js';

if (!document.getElementById('mails-css')) {
  document.head.append(h('link', { id: 'mails-css', rel: 'stylesheet', href: '/static/css/mails.css' }));
}

const NAV = lazy(() => [['', t('mails.ueberblick'), 'home'], ['posteingang', t('mails.posteingang'), 'mail'], ['rechnungen', t('mails.rechnungen'), 'file'],
  ['aufgaben', t('mails.aufgaben'), 'tasks'], ['entwuerfe', t('mails.entwuerfe'), 'edit'], ['quellen', t('mails.quellen'), 'server']]);
const KIND_ICON = { apple: 'monitor', thunderbird: 'mail', outlook: 'mail', ordner: 'folder' };
const INTERVALS = lazy(() => [[5, t('mails.alle5Minuten')], [10, t('mails.alle10Minuten')], [15, t('mails.alle15Minuten')], [30, t('mails.alle30Minuten')], [60, t('mails.stuendlich')], [360, t('mails.alle6Stunden')], [1440, t('mails.taeglich')]]);
const CATEGORY_CLASS = { rechnung: 'cat-invoice', aufgabe: 'cat-task', info: 'cat-info', neu: 'cat-new' };
const de = (n) => Number(n || 0).toLocaleString(locale());
const plural = (n, one, many) => `${de(n)} ${Number(n) === 1 ? one : many}`;
const day = (ts) => (ts ? new Date(ts * 1000).toLocaleDateString(locale(), { day: '2-digit', month: '2-digit', year: 'numeric' }) : '');
const short = (ts) => {
  if (!ts) return '';
  const date = new Date(ts * 1000);
  return date.toDateString() === new Date().toDateString()
    ? date.toLocaleTimeString(locale(), { hour: '2-digit', minute: '2-digit' })
    : date.toLocaleDateString(locale(), { day: '2-digit', month: '2-digit' });
};
const sender = (m) => m.from_name || m.from_addr || t('mails.unbekannt');

async function busy(button, label, work) {
  const old = [...button.childNodes];
  button.disabled = true;
  clear(button, h('span', { class: 'spinner' }), label);
  try { return await work(); } finally { button.disabled = false; clear(button, ...old); }
}

function pageHead(active, title, lead, counts = {}, ...actions) {
  return [
    h('nav', { class: 'segmented mail-nav', 'aria-label': t('mails.eMails') }, NAV.map(([id, label, ic]) => h('a', {
      href: `#/mails${id ? `/${id}` : ''}`, class: id === active ? 'active' : '', 'aria-current': id === active ? 'page' : null,
    }, icon(ic, 15), h('span', {}, label),
    id === 'rechnungen' && counts.rechnungen_offen ? h('b', { class: 'mail-pill' }, String(counts.rechnungen_offen)) : null,
    id === 'aufgaben' && counts.aufgaben_offen ? h('b', { class: 'mail-pill' }, String(counts.aufgaben_offen)) : null,
    id === 'posteingang' && counts.ungelesen ? h('b', { class: 'mail-pill soft' }, String(counts.ungelesen)) : null,
    id === 'entwuerfe' && counts.entwuerfe_offen ? h('b', { class: 'mail-pill' }, String(counts.entwuerfe_offen)) : null))),
    h('header', { class: 'page-head' },
      h('div', {}, h('h1', {}, title), lead ? h('p', { class: 'muted' }, lead) : null),
      actions.length ? h('div', { class: 'head-actions' }, actions) : null),
  ];
}

export async function renderMails(main, parts, query) {
  const [view, id] = parts;
  if (view === 'rechnungen') return renderInvoices(main, query);
  if (view === 'aufgaben') return renderTasks(main, query);
  if (view === 'posteingang') return renderInbox(main, query);
  if (view === 'mail' && id) return renderMail(main, id);
  if (view === 'entwuerfe') return renderDrafts(main, query, pageHead);
  if (view === 'entwurf' && id) return renderDraft(main, id, pageHead);
  if (view === 'neu') return renderNew(main, query, pageHead);
  if (view === 'quellen') return renderSources(main);
  return renderOverview(main);
}

// --- gemeinsame Bausteine -----------------------------------------------------------------------------------------
function dueBadge(item) {
  if (!item.due_date) return h('span', { class: 'muted small' }, t('mails.ohneFrist'));
  const text = t('mails.faellig', { isoDateLabel: isoDateLabel(item.due_date) });
  return h('span', { class: `mail-due${item.overdue ? ' overdue' : ''}` }, item.overdue ? icon('alert', 13) : icon('calendar', 13), item.overdue ? t('mails.ueberfaelligSeit', { isoDateLabel: isoDateLabel(item.due_date) }) : text);
}

function statusBadge(inv) {
  const cls = { offen: inv.overdue ? 'failed' : 'pending', bezahlt: 'ok', lastschrift: 'ok', ignoriert: '' }[inv.status] || '';
  return h('span', { class: `badge ${cls}` }, inv.status === 'offen' && inv.overdue ? t('mails.ueberfaellig') : t(`mailinvstatus.${inv.status}`, null, inv.status_label));
}

function invoiceRow(inv, reload, compact = false) {
  const pay = h('button', {
    class: 'btn small', type: 'button', title: t('mails.alsBezahltMarkieren'),
    onClick: async (event) => {
      event.preventDefault();
      await patch(`/mails/rechnungen/${inv.id}`, { status: inv.status === 'bezahlt' ? 'offen' : 'bezahlt' });
      toast(inv.status === 'bezahlt' ? t('mails.wiederOffen') : t('mails.markedPaid', { issuer: inv.issuer }));
      reload();
    },
  }, icon(inv.status === 'bezahlt' ? 'retry' : 'check', 14), inv.status === 'bezahlt' ? t('mails.wiederOffen2') : t('mails.bezahlt'));
  const pdf = (inv.attachments || []).find((a) => /\.pdf$/i.test(a.name));
  return h('article', { class: `mail-invoice glass${inv.overdue ? ' overdue' : ''} st-${inv.status}` },
    h('div', { class: 'mail-invoice-main' },
      h('span', { class: `mail-kind kind-${inv.kind}` }, icon(inv.kind === 'gutschrift' ? 'download' : 'file', 16)),
      h('div', { class: 'mail-invoice-title' },
        h('strong', {}, inv.issuer || t('mails.unbekannt')),
        h('span', { class: 'muted small' }, [t(`mailinvkind.${inv.kind}`, null, inv.kind_label), inv.number ? t('mails.nr', { number: inv.number }) : null, inv.ts ? t('mails.received', { day: day(inv.ts) }) : null].filter(Boolean).join(' · ')),
        compact ? null : h('a', { class: 'small mail-link', href: `#/mails/mail/${inv.mail_id}` }, icon('mail', 13), ` ${inv.subject || t('mails.mailOeffnen')}`)),
      h('div', { class: 'mail-amount' }, h('b', {}, inv.amount_text), dueBadge(inv))),
    compact ? null : h('div', { class: 'mail-invoice-foot' },
      statusBadge(inv),
      inv.iban ? h('span', { class: 'tag mono', title: t('mails.ibanAusDerRechnung') }, inv.iban.replace(/(.{4})/g, '$1 ').trim()) : null,
      h('span', { class: 'grow' }),
      pdf ? h('a', { class: 'btn ghost small', href: `/api/mails/mail/${inv.mail_id}/anhang?name=${encodeURIComponent(pdf.name)}`, target: '_blank', rel: 'noopener' }, icon('doc', 14), 'PDF') : null,
      inv.status !== 'ignoriert' ? pay : null,
      h('button', {
        class: 'icon-btn', type: 'button', title: inv.status === 'ignoriert' ? t('mails.wiederAufnehmen') : t('mails.ignorierenKeineRechnung'),
        onClick: async () => { await patch(`/mails/rechnungen/${inv.id}`, { status: inv.status === 'ignoriert' ? 'offen' : 'ignoriert' }); reload(); },
      }, icon(inv.status === 'ignoriert' ? 'retry' : 'x', 15))));
}

function taskRow(task, reload, compact = false) {
  const done = task.status === 'erledigt';
  const board = task.todo_id
    ? h('a', { class: 'btn ghost small', href: `#/aufgaben?aufgabe=${task.todo_id}` }, icon('check', 14), t('mails.imAufgabenBoard'))
    : h('button', {
      class: 'btn small', type: 'button',
      onClick: async (event) => {
        await busy(event.currentTarget, t('mails.uebernimmt'), () => post(`/mails/aufgaben/${task.id}/board`, {}));
        toast(t('mails.stehtJetztImAufgaben'));
        reload();
      },
    }, icon('plus', 14), t('mails.insAufgabenBoard'));
  return h('article', { class: `mail-task glass prio-${task.priority}${done ? ' done' : ''}${task.overdue ? ' overdue' : ''}` },
    h('label', { class: 'mail-check', title: done ? t('mails.wiederOeffnen') : t('mails.erledigt') },
      h('input', { type: 'checkbox', checked: done, 'aria-label': t('mails.erledigt'), onChange: async (e) => { await patch(`/mails/aufgaben/${task.id}`, { status: e.target.checked ? 'erledigt' : 'offen' }); reload(); } }), h('i')),
    h('div', { class: 'mail-task-body' },
      h('strong', {}, task.title),
      h('span', { class: 'muted small' }, `${sender(task)} · `, h('a', { href: `#/mails/mail/${task.mail_id}` }, task.subject || t('mails.mailOeffnen')), task.ts ? ` · ${short(task.ts)}` : ''),
      compact ? null : h('div', { class: 'mail-task-meta' },
        dueBadge(task), task.priority === 'hoch' ? h('span', { class: 'badge failed' }, t('mails.dringend')) : null)),
    compact ? (task.due_date ? dueBadge(task) : null) : h('div', { class: 'mail-task-actions' }, done ? null : board,
      h('button', { class: 'icon-btn', type: 'button', title: t('mails.verwerfenKeineAufgabe'), onClick: async () => { await patch(`/mails/aufgaben/${task.id}`, { status: 'verworfen' }); toast(t('mails.verworfen')); reload(); } }, icon('x', 15))));
}

function mailRow(mail) {
  return h('a', { class: `mail-row${mail.seen ? '' : ' unseen'}`, href: `#/mails/mail/${mail.id}` },
    h('span', { class: `mail-cat ${CATEGORY_CLASS[mail.category] || ''}`, title: mail.category_label }, icon(mail.category === 'rechnung' ? 'file' : mail.category === 'aufgabe' ? 'tasks' : 'mail', 14)),
    h('span', { class: 'mail-row-from' }, sender(mail)),
    h('span', { class: 'mail-row-subject' }, h('b', {}, mail.subject || t('mails.ohneBetreff')), h('span', { class: 'muted' }, ` – ${mail.summary || ''}`)),
    mail.attachments?.length ? h('span', { class: 'muted', title: mail.attachments.map((a) => a.name).join(', ') }, icon('clip', 14)) : h('span'),
    h('span', { class: 'mail-row-date muted small' }, short(mail.ts)));
}

function emptyState(overview) {
  return h('section', { class: 'panel glass mail-hero' },
    h('div', { class: 'mail-hero-icon' }, icon('mail', 30)),
    h('h2', {}, t('mails.mailsVomMacOder')),
    h('p', { class: 'muted' }, t('mails.gisLiestDieMails')),
    h('a', { class: 'btn primary', href: '#/mails/quellen' }, icon('plus', 15), overview.found?.length ? tn('mails.postfachGefundenEinrichten', overview.found.length) : t('mails.quelleEinrichten')));
}

// --- Überblick ----------------------------------------------------------------------------------------------------
async function renderOverview(main) {
  const page = h('div', { class: 'page wide mail-page' });
  let timer = null;
  const draw = async () => {
    const [overview, inv, tasks, recent] = await Promise.all([get('/mails/overview'), get('/mails/rechnungen?status=offen'), get('/mails/aufgaben?status=offen'), get('/mails/liste')]);
    const s = overview.stats;
    const running = overview.sources.find((src) => src.state?.running);
    const fetchBtn = h('button', {
      class: 'btn primary', type: 'button', disabled: !overview.sources.some((src) => src.here && src.enabled),
      onClick: async () => {
        for (const src of overview.sources.filter((x) => x.here && x.enabled)) {
          try { await post(`/mails/quellen/${src.id}/abrufen`, {}); } catch (error) { toast(error.message, 'error'); }
        }
        toast(t('mails.gisHoltNeueMails'));
        schedule(800);
      },
    }, icon('refresh', 15), t('mails.jetztAbrufen'));
    clear(page,
      ...pageHead('', t('mails.eMails'), t('mails.mailsVonIhremMac'), s, fetchBtn),
      running ? progressNote(running) : null,
      !overview.sources.length ? emptyState(overview) : null,
      h('div', { class: 'kpis mail-kpis' },
        h('a', { class: `kpi${s.rechnungen_ueberfaellig ? ' neg' : ''}`, href: '#/mails/rechnungen' }, h('span', { class: 'kpi-label' }, t('mails.offeneRechnungen')), h('span', { class: 'kpi-value' }, s.summe_offen_text), h('span', { class: 'trend' }, `${t('mails.openCount', { n: s.rechnungen_offen })}${s.rechnungen_ueberfaellig ? t('mails.ueberfaellig2', { rechnungen_ueberfaellig: s.rechnungen_ueberfaellig }) : ''}`)),
        h('a', { class: `kpi${s.aufgaben_ueberfaellig ? ' neg' : ''}`, href: '#/mails/aufgaben' }, h('span', { class: 'kpi-label' }, t('mails.aufgabenAusMails')), h('span', { class: 'kpi-value' }, de(s.aufgaben_offen)), h('span', { class: 'trend' }, s.aufgaben_ueberfaellig ? t('mails.ueberfaellig3', { aufgaben_ueberfaellig: s.aufgaben_ueberfaellig }) : t('mails.openWord'))),
        h('a', { class: 'kpi', href: '#/mails/posteingang' }, h('span', { class: 'kpi-label' }, t('mails.mailsInGis')), h('span', { class: 'kpi-value' }, de(s.mails)), h('span', { class: 'trend' }, s.ungelesen ? t('mails.unreadCount', { n: de(s.ungelesen) }) : s.letzte ? t('mails.newest', { when: relTime(s.letzte) }) : t('mails.nochKeine'))),
        h('a', { class: 'kpi', href: '#/mails/quellen' }, h('span', { class: 'kpi-label' }, t('mails.quellen')), h('span', { class: 'kpi-value' }, de(overview.sources.length)), h('span', { class: 'trend' }, overview.ai ? t('mails.kiOrdnetEin') : t('mails.festeRegeln')))),
      h('div', { class: 'mail-columns' },
        h('section', { class: 'panel glass' },
          h('header', { class: 'mail-section-head' }, h('h3', {}, icon('file', 17), t('mails.rechnungen')), h('a', { class: 'small', href: '#/mails/rechnungen' }, t('mails.alleAnzeigen'))),
          inv.items.length ? h('div', { class: 'mail-list' }, inv.items.slice(0, 6).map((i) => invoiceRow(i, draw))) : h('p', { class: 'muted' }, t('mails.keineOffenenRechnungen'))),
        h('section', { class: 'panel glass' },
          h('header', { class: 'mail-section-head' }, h('h3', {}, icon('tasks', 17), t('mails.aufgaben')), h('a', { class: 'small', href: '#/mails/aufgaben' }, t('mails.alleAnzeigen'))),
          tasks.items.length ? h('div', { class: 'mail-list' }, tasks.items.slice(0, 6).map((item) => taskRow(item, draw))) : h('p', { class: 'muted' }, t('mails.keineOffenenAufgabenAus')))),
      recent.items.length ? h('section', { class: 'panel glass' },
        h('header', { class: 'mail-section-head' }, h('h3', {}, icon('mail', 17), t('mails.zuletztEingegangen')), h('a', { class: 'small', href: '#/mails/posteingang' }, t('mails.posteingang'))),
        h('div', { class: 'mail-rows' }, recent.items.slice(0, 8).map(mailRow))) : null);
    if (running) schedule(2000);
  };
  const schedule = (ms) => { clearTimeout(timer); timer = setTimeout(() => whenDropdownsClosed(() => { if (page.isConnected) draw().catch(() => {}); }), ms); };
  await draw();
  clear(main, page);
  return () => clearTimeout(timer);
}

function progressNote(src) {
  const st = src.state || {};
  const pct = st.phase === 'einordnen' && st.total ? Math.round(100 * st.done / st.total) : null;
  return h('div', { class: 'note mail-progress' }, h('span', { class: 'spinner' }),
    h('span', {}, st.phase === 'einordnen' && st.total ? t('mails.ordnetVonMailsEin', { label: src.label, done: st.done, total: st.total }) : t('mails.liestNeueMails', { label: src.label })),
    pct !== null ? h('span', { class: 'mail-bar' }, h('i', { style: `width:${pct}%` })) : null);
}

// --- Rechnungen ---------------------------------------------------------------------------------------------------
async function renderInvoices(main, query) {
  let status = query.get('status') || 'offen';
  const page = h('div', { class: 'page wide mail-page' });
  const draw = async () => {
    const data = await get(`/mails/rechnungen?status=${status}`);
    const s = data.stats;
    const filter = h('div', { class: 'segmented', role: 'tablist' }, [['offen', t('mails.offen')], ['erledigt', t('mails.bezahltLastschrift')], ['alle', t('mails.alle')], ['ignoriert', t('mails.ignoriert')]].map(([key, label]) => h('button', {
      type: 'button', class: key === status ? 'active' : '', onClick: () => { status = key; history.replaceState(null, '', `#/mails/rechnungen?status=${key}`); draw(); },
    }, label)));
    clear(page,
      ...pageHead('rechnungen', t('mails.rechnungen'), t('mails.ausIhrenMailsErkannt'), s),
      h('div', { class: 'mail-toolbar' }, filter, h('span', { class: 'mail-sum' }, t('mails.offenGesamt'), h('b', {}, s.summe_offen_text), s.rechnungen_ueberfaellig ? h('span', { class: 'mail-due overdue' }, icon('alert', 13), t('mails.ueberfaellig4', { rechnungen_ueberfaellig: s.rechnungen_ueberfaellig })) : null)),
      data.items.length ? h('div', { class: 'mail-list' }, data.items.map((i) => invoiceRow(i, draw)))
        : h('div', { class: 'empty glass' }, icon('check', 28), h('h2', {}, status === 'offen' ? t('mails.nichtsOffen') : t('mails.keineRechnungen')), h('p', { class: 'muted' }, status === 'offen' ? t('mails.alleErkanntenRechnungenSind') : t('mails.hierIstNochNichts'))),
      h('p', { class: 'note' }, icon('info', 14), h('span', {}, t('mails.gisZahltNichtsUnd'))));
  };
  await draw();
  clear(main, page);
  return null;
}

// --- Aufgaben ------------------------------------------------------------------------------------------------------
async function renderTasks(main, query) {
  let status = query.get('status') || 'offen';
  const page = h('div', { class: 'page wide mail-page' });
  const draw = async () => {
    const data = await get(`/mails/aufgaben?status=${status}`);
    const filter = h('div', { class: 'segmented', role: 'tablist' }, [['offen', t('mails.offen')], ['erledigt', t('mails.erledigt')], ['alle', t('mails.alle')]].map(([key, label]) => h('button', {
      type: 'button', class: key === status ? 'active' : '', onClick: () => { status = key; draw(); },
    }, label)));
    const open = data.items.filter((task) => !task.todo_id && task.status === 'offen');
    const allBtn = open.length > 1 ? h('button', {
      class: 'btn small', type: 'button',
      onClick: async (event) => {
        await busy(event.currentTarget, t('mails.uebernimmt'), async () => { for (const item of open) await post(`/mails/aufgaben/${item.id}/board`, {}); });
        toast(t('mails.aufgabenStehenJetztIm', { openCount: open.length }));
        draw();
      },
    }, icon('plus', 14), t('mails.alleInsAufgabenBoard', { openCount: open.length })) : null;
    clear(page,
      ...pageHead('aufgaben', t('mails.aufgabenAusMails'), t('mails.werWillBisWann'), data.stats),
      h('div', { class: 'mail-toolbar' }, filter, allBtn),
      data.items.length ? h('div', { class: 'mail-list' }, data.items.map((item) => taskRow(item, draw)))
        : h('div', { class: 'empty glass' }, icon('check', 28), h('h2', {}, t('mails.nichtsZuTun')), h('p', { class: 'muted' }, t('mails.keineBittenAusIhren'))));
  };
  await draw();
  clear(main, page);
  return null;
}

// --- Posteingang: Ansichten · Liste · Lesebereich ------------------------------------------------------------------
const SORTS = lazy(() => [['neu', t('mails.neuesteZuerst')], ['alt', t('mails.aeltesteZuerst')], ['absender', t('mails.nachAbsender')]]);
const VIEW_ICON = { '': 'mail', ungelesen: 'eye', rechnung: 'file', aufgabe: 'tasks', info: 'info', newsletter: 'rss', anhang: 'clip', entwurf: 'edit', neu: 'spark' };
const HUES = [210, 160, 28, 280, 340, 190, 45, 120];
const initials = (m) => (sender(m).replace(/[^\p{L}\s]/gu, '').trim().split(/\s+/).map((w) => w[0]).join('').slice(0, 2) || '@').toUpperCase();
const hue = (text) => HUES[[...String(text || '')].reduce((a, c) => (a + c.charCodeAt(0)) % HUES.length, 0)];
function avatarFor(m, size = 34) {
  return h('span', { class: 'mi-avatar', style: `--h:${hue(m.from_addr || m.from_name)};width:${size}px;height:${size}px`, 'aria-hidden': 'true' }, initials(m));
}

function dayGroup(ts) {
  if (!ts) return t('mails.ohneDatum');
  const date = new Date(ts * 1000);
  const today = new Date(); today.setHours(0, 0, 0, 0);
  const diff = Math.floor((today - new Date(date.getFullYear(), date.getMonth(), date.getDate())) / 86400000);
  if (diff <= 0) return t('mails.heute');
  if (diff === 1) return t('mails.gestern');
  if (diff < 7) return t('mails.dieseWoche');
  if (diff < 31) return t('mails.diesenMonat');
  return date.toLocaleDateString(locale(), { month: 'long', year: 'numeric' });
}

function inboxRow(mail, selected, onPick) {
  return h('a', {
    class: `mi-row${mail.seen ? '' : ' unseen'}${selected ? ' selected' : ''}`, href: `#/mails/mail/${mail.id}`, 'data-id': mail.id,
    onClick: (event) => { if (onPick && !event.metaKey && !event.ctrlKey && window.matchMedia('(min-width: 1101px)').matches) { event.preventDefault(); onPick(mail.id); } },
  },
  avatarFor(mail),
  h('div', { class: 'mi-row-main' },
    h('div', { class: 'mi-row-top' }, h('span', { class: 'mi-from' }, sender(mail)), h('span', { class: 'mi-date' }, short(mail.ts))),
    h('div', { class: 'mi-subject' }, mail.subject || t('mails.ohneBetreff')),
    h('div', { class: 'mi-snippet' }, mail.summary || ''),
    h('div', { class: 'mi-tags' },
      mail.category !== 'info' ? h('span', { class: `mi-tag ${CATEGORY_CLASS[mail.category] || ''}` }, mail.category_label) : null,
      mail.newsletter ? h('span', { class: 'mi-tag' }, t('mails.newsletter')) : null,
      mail.attachments?.length ? h('span', { class: 'mi-tag', title: mail.attachments.map((a) => a.name).join(', ') }, icon('clip', 11), String(mail.attachments.length)) : null,
      mail.drafts ? h('span', { class: 'mi-tag cat-draft' }, icon('edit', 11), t('mails.entwurf')) : null)));
}

async function renderInbox(main, query) {
  const params = { ansicht: query.get('ansicht') ?? (query.get('kategorie') || ''), konto: query.get('konto') || '', q: query.get('q') || '', sortierung: query.get('sortierung') || 'neu' };
  let selected = query.get('mail') || '';
  let items = [];
  let offset = 0;
  const page = h('div', { class: 'page wide mail-page mi-page' });
  const side = h('aside', { class: 'mi-side glass', 'aria-label': t('mails.ansichten') });
  const list = h('div', { class: 'mi-items', role: 'list' });
  const reader = h('section', { class: 'mi-reader glass', 'aria-label': t('mails.lesebereich') });
  const count = h('span', { class: 'muted small' });
  const search = h('input', { type: 'search', placeholder: t('mails.absenderBetreffTextOder'), 'aria-label': t('mails.mailsDurchsuchen'), value: params.q });
  const sort = h('select', { 'aria-label': t('mails.sortierung'), onChange: () => { params.sortierung = sort.value; load(); } }, SORTS.map(([id, label]) => h('option', { value: id, selected: id === params.sortierung }, label)));
  const more = h('button', { class: 'btn ghost small mi-more', type: 'button', onClick: () => { offset += 60; load(true); } }, t('mails.mehrLaden'));
  const readAll = h('button', {
    class: 'icon-btn', type: 'button', title: t('mails.alleAlsGelesenMarkieren'),
    onClick: async () => { await post('/mails/gelesen', { alle: true }); toast(t('mails.alleAlsGelesenMarkiert')); load(); drawSide(); },
  }, icon('check', 16));
  const remember = () => {
    const q = new URLSearchParams();
    if (params.ansicht) q.set('ansicht', params.ansicht);
    if (params.konto) q.set('konto', params.konto);
    if (params.q) q.set('q', params.q);
    if (params.sortierung !== 'neu') q.set('sortierung', params.sortierung);
    if (selected) q.set('mail', selected);
    history.replaceState(null, '', `#/mails/posteingang${q.toString() ? `?${q}` : ''}`);
  };

  const drawSide = async () => {
    const facets = await get('/mails/facetten');
    const entry = (active, ic, label, n, unseen, onClick, cls = '') => h('button', { type: 'button', class: `mi-view${active ? ' active' : ''} ${cls}`, onClick },
      icon(ic, 15), h('span', { class: 'mi-view-label' }, label), unseen ? h('b', { class: 'mi-count unseen', title: t('mails.unreadCount', { n: unseen }) }, de(unseen)) : h('span', { class: 'mi-count' }, n ? de(n) : ''));
    clear(side,
      h('a', { class: 'btn primary mi-new', href: '#/mails/neu' }, icon('edit', 15), t('mails.neueMail')),
      h('nav', { class: 'mi-views' }, facets.views.filter((v) => v.id === '' || v.total).map((v) => entry(params.ansicht === v.id && !params.konto, VIEW_ICON[v.id] || 'mail', v.label, v.total, v.id === 'ungelesen' ? 0 : v.unseen,
        () => { params.ansicht = v.id; params.konto = ''; load(); drawSide(); }))),
      facets.accounts.length > 1 || facets.accounts[0]?.label ? h('div', { class: 'mi-side-group' }, h('span', { class: 'mi-side-title' }, t('mails.postfaecher')),
        h('nav', { class: 'mi-views' }, facets.accounts.map((a) => entry(params.konto === a.id, 'server', a.label, a.total, a.unseen,
          () => { params.konto = params.konto === a.id ? '' : a.id; params.ansicht = ''; load(); drawSide(); }, 'mi-account')))) : null,
      h('div', { class: 'mi-side-group' }, h('span', { class: 'mi-side-title' }, t('mails.entwuerfe')),
        h('a', { class: 'mi-view', href: '#/mails/entwuerfe' }, icon('edit', 15), h('span', { class: 'mi-view-label' }, t('mails.offeneEntwuerfe')), h('span', { class: 'mi-count' }, facets.drafts_open ? de(facets.drafts_open) : ''))));
  };

  const drawList = (append) => {
    if (!append) clear(list);
    let last = append ? list.dataset.last || '' : '';
    const nodes = [];
    for (const mail of append ? items.slice(offset) : items) {
      const group = params.sortierung === 'absender' ? '' : dayGroup(mail.ts);
      if (group && group !== last) { nodes.push(h('div', { class: 'mi-group' }, group)); last = group; }
      nodes.push(inboxRow(mail, mail.id === selected, pick));
    }
    list.dataset.last = last;
    list.append(...nodes);
    if (!items.length) clear(list, h('div', { class: 'mi-none' }, icon('mail', 26), h('p', { class: 'muted' }, params.q ? t('mails.keineMailsZu', { q: params.q }) : t('mails.hierIstNichts'))));
  };

  async function load(append = false) {
    if (!append) offset = 0;
    params.q = search.value.trim();
    const q = new URLSearchParams({ q: params.q, ansicht: params.ansicht, konto: params.konto, sortierung: params.sortierung, offset: String(offset) });
    const data = await get(`/mails/liste?${q}`);
    items = append ? items.concat(data.items) : data.items;
    drawList(append);
    count.textContent = `${plural(data.total, t('mails.mail'), t('mails.mails'))}${data.unseen ? t('mails.ungelesen', { de: de(data.unseen) }) : ''}`;
    more.hidden = offset + 60 >= data.total;
    remember();
    if (window.matchMedia('(min-width: 1101px)').matches) {
      if (!append && (!selected || !items.some((m) => m.id === selected)) && items.length) pick(items[0].id, false);
      else if (!items.length) { selected = ''; drawReaderEmpty(); }
    }
  }

  const drawReaderEmpty = () => clear(reader, h('div', { class: 'mi-reader-empty' }, icon('mail', 34), h('p', { class: 'muted' }, t('mails.mailLinksAuswaehlenHier'))));

  async function pick(id, focusRow = true) {
    selected = id;
    remember();
    list.querySelectorAll('.mi-row').forEach((row) => row.classList.toggle('selected', row.dataset.id === id));
    const row = list.querySelector(`.mi-row[data-id="${CSS.escape(id)}"]`);
    if (focusRow) row?.scrollIntoView({ block: 'nearest' });
    clear(reader, h('div', { class: 'mi-reader-empty' }, h('span', { class: 'spinner' })));
    try {
      const mail = await get(`/mails/mail/${id}`);
      if (selected !== id) return;
      row?.classList.remove('unseen');
      const item = items.find((m) => m.id === id);
      if (item && !item.seen) { item.seen = 1; drawSide().catch(() => {}); }
      clear(reader, ...mailView(mail, { compact: true, reload: () => pick(id, false), onSeen: () => { load(); drawSide(); } }));
    } catch (error) { clear(reader, h('p', { class: 'form-error' }, error.message)); }
  }

  let debounce;
  search.addEventListener('input', () => { clearTimeout(debounce); debounce = setTimeout(() => load(), 250); });
  const onKey = (event) => {
    if (!page.isConnected) { document.removeEventListener('keydown', onKey); return; }
    if (event.target.closest('input, textarea, select, [contenteditable]') || event.metaKey || event.ctrlKey || event.altKey) return;
    const index = items.findIndex((m) => m.id === selected);
    if ((event.key === 'j' || event.key === 'ArrowDown') && index < items.length - 1) { event.preventDefault(); pick(items[index + 1].id); }
    if ((event.key === 'k' || event.key === 'ArrowUp') && index > 0) { event.preventDefault(); pick(items[index - 1].id); }
    if (event.key === 'r' && selected) { event.preventDefault(); reader.querySelector('.md-wish')?.focus(); }
    if (event.key === '/') { event.preventDefault(); search.focus(); }
  };
  document.addEventListener('keydown', onKey);

  const stats = (await get('/mails/overview')).stats;
  clear(page, ...pageHead('posteingang', t('mails.posteingang'), t('mails.alleMailsDieGis'), stats),
    h('div', { class: 'mi-layout' },
      side,
      h('section', { class: 'mi-list glass' },
        h('div', { class: 'mi-list-head' }, h('label', { class: 'mail-search' }, icon('search', 15), search), sort, readAll),
        h('div', { class: 'mi-list-sub' }, count, h('span', { class: 'muted small mi-keys' }, t('mails.jKBlaetternR'))),
        list, more),
      reader));
  drawReaderEmpty();
  await Promise.all([drawSide(), load()]);
  clear(main, page);
  return () => document.removeEventListener('keydown', onKey);
}

// --- Eine Mail: als Lesebereich im Posteingang oder als ganze Seite ----------------------------------------------------
function mailView(mail, { compact = false, reload, onSeen } = {}) {
  const setCat = async (kategorie) => { await post(`/mails/mail/${mail.id}/einordnen`, { kategorie }); toast(t('mails.neuEingeordnet')); reload(); };
  const reclass = h('button', { class: 'btn ghost small', type: 'button', title: t('mails.mitRegelnUndKI'), onClick: async (e) => { await busy(e.currentTarget, t('mails.ordnetEin'), () => post(`/mails/mail/${mail.id}/neu-einordnen`, {})); reload(); } }, icon('refresh', 14), t('mails.neuEinordnen'));
  const drafts = h('div', { class: 'mi-drafts' });
  const showDraft = (draft) => {
    clear(drafts, composer(draft, { onChange: () => {}, onClose: () => reload() }));
    drafts.scrollIntoView({ block: 'start', behavior: 'smooth' });
  };
  if (mail.drafts?.length) {
    drafts.append(...mail.drafts.map((d) => h('button', { class: 'mi-draft-link', type: 'button', onClick: () => showDraft(d) },
      icon('edit', 14), h('span', {}, `${t(`maildraftkind.${d.kind}`, null, d.kind_label)} · ${t(`maildraftstatus.${d.status}`, null, d.status_label)} · ${relTime(d.updated_at)}`), h('span', { class: 'muted small' }, d.model_label))));
  }
  const unread = h('button', {
    class: 'icon-btn', type: 'button', title: t('mails.alsUngelesenMarkieren'),
    onClick: async () => { await post('/mails/gelesen', { ids: [mail.id], gelesen: false }); toast(t('mails.alsUngelesenMarkiert')); onSeen?.(); },
  }, icon('eye', 16));
  const remove = h('button', { class: 'icon-btn', type: 'button', title: t('mails.ausGisLoeschen'), onClick: async () => { if (!await confirmDialog(t('mails.mailAusGisLoeschen'), t('mails.dieMailVerschwindetAus'), t('common.delete'))) return; await del(`/mails/mail/${mail.id}`); if (compact) onSeen?.(); else location.hash = '#/mails/posteingang'; } }, icon('trash', 16));
  return [
    h('header', { class: `mail-reader-head${compact ? '' : ' glass'}` },
      h('div', { class: 'mail-reader-top' }, h('span', { class: `mail-cat big ${CATEGORY_CLASS[mail.category] || ''}` }, mail.category_label),
        mail.processed_by ? h('span', { class: 'muted small' }, mail.processed_by === 'hand' ? t('mails.vonHandEingeordnet') : mail.processed_by.startsWith('ki:') ? t('mails.eingeordnetMit', { slice: mail.processed_by.slice(3) }) : t('mails.eingeordnetNachRegeln')) : null,
        mail.newsletter ? h('span', { class: 'tag' }, t('mails.newsletterAutomatisch')) : null,
        h('span', { class: 'grow' }), unread,
        compact ? h('a', { class: 'icon-btn', href: `#/mails/mail/${mail.id}`, title: t('mails.alsGanzeSeiteOeffnen') }, icon('external', 16)) : null, remove),
      h(compact ? 'h2' : 'h1', { class: 'mi-title' }, mail.subject || t('mails.ohneBetreff')),
      h('div', { class: 'mi-sender' }, avatarFor(mail, 40),
        h('div', {}, h('strong', {}, sender(mail)), h('span', { class: 'muted small' }, mail.from_addr),
          h('span', { class: 'muted small' }, [mail.to?.length ? t('mails.an', { to: mail.to.join(', ') }) : null, mail.cc?.length ? t('mails.cc', { cc: mail.cc.join(', ') }) : null].filter(Boolean).join(' · '))),
        h('span', { class: 'grow' }),
        h('span', { class: 'muted small mi-when' }, mail.ts ? new Date(mail.ts * 1000).toLocaleString(locale(), { weekday: 'short', day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' }) : '–',
          h('br'), [mail.account, mail.folder].filter(Boolean).join(' · '))),
      mail.summary ? h('p', { class: 'mail-summary' }, icon('spark', 14), mail.summary) : null,
      h('div', { class: 'mail-reader-actions' },
        h('span', { class: 'small muted' }, t('mails.einordnen')),
        ...[['rechnung', t('mails.rechnung'), 'file'], ['aufgabe', t('mails.aufgabe'), 'tasks'], ['info', t('mails.nurInfo'), 'mail']].map(([key, label, ic]) => h('button', { class: `btn small${mail.category === key ? ' primary' : ''}`, type: 'button', onClick: () => setCat(key).catch((e) => toast(e.message, 'error')) }, icon(ic, 14), label)),
        reclass)),
    replyBox(mail, { onDraft: showDraft, compact }),
    drafts,
    mail.invoices.length ? h('section', { class: 'mail-list' }, mail.invoices.map((i) => invoiceRow({ ...i, attachments: mail.attachments }, reload, false))) : null,
    mail.tasks.filter((task) => task.status !== 'verworfen').length ? h('section', { class: 'mail-list' }, mail.tasks.filter((task) => task.status !== 'verworfen').map((item) => taskRow(item, reload))) : null,
    mail.attachments.length ? h('div', { class: 'mail-attachments' }, mail.attachments.map((a) => h(mail.has_original ? 'a' : 'span', {
      class: 'tag', href: mail.has_original ? `/api/mails/mail/${mail.id}/anhang?name=${encodeURIComponent(a.name)}` : null, target: '_blank', rel: 'noopener', title: a.gelesen ? t('mails.textGelesen') : '',
    }, icon('clip', 13), a.name, a.gelesen ? icon('check', 12) : null))) : null,
    h('article', { class: `mail-body${compact ? '' : ' panel glass'}` }, mail.body || h('span', { class: 'muted' }, t('mails.keinText'))),
    mail.thread?.length ? h('section', { class: 'mi-thread' }, h('h4', {}, icon('layers', 14), t('mails.verlaufUndWeitereMails', { sender: sender(mail) })),
      mail.thread.map((item) => h('a', { class: 'mi-thread-row', href: `#/mails/mail/${item.id}` }, h('span', {}, item.subject || t('mails.ohneBetreff')), h('span', { class: 'muted small' }, `${sender(item)} · ${day(item.ts)}`)))) : null,
  ];
}

async function renderMail(main, id) {
  const page = h('div', { class: 'page mail-page mail-reader' });
  const draw = async () => {
    const mail = await get(`/mails/mail/${id}`);
    clear(page, h('a', { class: 'back-link small', href: '#/mails/posteingang' }, t('mails.posteingang2')), ...mailView(mail, { reload: draw }));
  };
  await draw();
  clear(main, page);
  return null;
}

// --- Quellen -------------------------------------------------------------------------------------------------------
async function renderSources(main) {
  const page = h('div', { class: 'page wide mail-page' });
  let timer = null;
  const draw = async () => {
    const data = await get('/mails/overview');
    clear(page,
      ...pageHead('quellen', t('mails.woherKommenDieMails'), t('mails.gisLiestPostfaecherDie'), data.stats),
      !data.enabled ? h('p', { class: 'note' }, icon('info', 14), h('span', {}, t('mails.derEMailAbruf'))) : null,
      data.sources.length ? h('div', { class: 'mail-sources' }, data.sources.map((s) => sourceCard(s, draw))) : null,
      addPanel(data, draw), whyPanel(data));
    if (data.running) { clearTimeout(timer); timer = setTimeout(() => whenDropdownsClosed(() => { if (page.isConnected) draw().catch(() => {}); }), 2000); }
  };
  await draw();
  clear(main, page);
  return () => clearTimeout(timer);
}

function sourceLine(src) {
  const st = src.state || {};
  if (!src.here) return h('span', { class: 'muted small' }, icon('monitor', 13), t('mails.liegtAufGisRuft', { host: src.host }));
  if (st.running) return progressNote(src);
  if (st.error) return h('span', { class: 'small mail-error' }, icon('alert', 13), ` ${st.error}`);
  if (!src.last_run) return h('span', { class: 'muted small' }, t('mails.nochNichtAbgerufen'));
  const parts = [t('mails.zuletzt', { last_run: relTime(src.last_run) }), st.added ? plural(st.added, t('mails.neueMail2'), t('mails.neueMails')) : t('mails.nichtsNeues')];
  if (st.invoices) parts.push(plural(st.invoices, t('mails.rechnung'), t('mails.rechnungen')));
  if (st.tasks) parts.push(t('mails.mitAufgaben', { tasks: st.tasks }));
  if (st.more) parts.push(t('mails.weitereFolgenInEiner'));
  return h('span', { class: 'small' }, icon('check', 13), ` ${parts.join(' · ')}`);
}

function sourceCard(src, reload) {
  const save = async (changes) => { try { await patch(`/mails/quellen/${src.id}`, changes); } catch (error) { toast(error.message, 'error'); } reload(); };
  const runBtn = h('button', {
    class: 'btn primary small', type: 'button', disabled: !src.here || src.state?.running,
    onClick: async () => { try { await post(`/mails/quellen/${src.id}/abrufen`, {}); toast(t('mails.gisHoltNeueMails')); } catch (error) { toast(error.message, 'error'); } setTimeout(reload, 600); },
  }, icon('refresh', 14), t('mails.jetztAbrufen'));
  return h('article', { class: 'panel glass mail-source' },
    h('header', { class: 'mail-source-head' },
      h('span', { class: 'mail-source-icon' }, icon(KIND_ICON[src.kind] || 'mail', 18)),
      h('div', { class: 'mail-source-title' }, h('strong', {}, src.label), h('span', { class: 'muted small mono' }, `${t(`mailsource.${src.kind}`, null, src.kind_label)} · ${src.path}`), sourceLine(src)),
      h('div', { class: 'mail-source-actions' },
        h('span', { class: 'muted small' }, plural(src.mails, t('mails.mail'), t('mails.mails'))),
        h('select', { 'aria-label': t('mails.takt'), disabled: !src.here, onChange: (e) => save({ interval_min: Number(e.target.value) }) },
          INTERVALS.map(([min, label]) => h('option', { value: min, selected: min === src.interval_min }, label)),
          INTERVALS.some(([min]) => min === src.interval_min) ? null : h('option', { value: src.interval_min, selected: true }, t('mails.alleMin', { interval_min: src.interval_min }))),
        h('label', { class: 'switch', title: src.enabled ? t('mails.aktiv') : t('mails.pausiert') }, h('input', { type: 'checkbox', checked: src.enabled, 'aria-label': t('mails.automatischAbrufen'), onChange: (e) => save({ enabled: e.target.checked }) }), h('i')),
        runBtn,
        h('button', {
          class: 'icon-btn', type: 'button', title: t('mails.quelleEntfernen'),
          onClick: async () => {
            if (!await confirmDialog(t('mails.quelleEntfernen2'), t('mails.gisRuftDieseQuelle'), t('mails.entfernen'))) return;
            await del(`/mails/quellen/${src.id}`);
            reload();
          },
        }, icon('trash', 16)))),
    src.state?.skipped?.length ? h('p', { class: 'note' }, icon('info', 14), h('span', {}, t('mails.dateiEnLiessenSich', { skippedCount: src.state.skipped.length }), src.state.skipped.map((s) => `${s.file} – ${s.error}`).join(' · '))) : null);
}

function addPanel(data, reload) {
  const create = async (button, kind, path = '') => {
    try {
      const src = await busy(button, t('mails.richtetEin'), () => post('/mails/quellen', { kind, path }));
      await post(`/mails/quellen/${src.id}/abrufen`, {});
      toast(t('mails.eingerichtetGisLiestDie', { label: src.label, days: data.days }));
    } catch (error) { toast(error.message, 'error'); }
    reload();
  };
  if (!data.may_configure) {
    return h('section', { class: 'panel glass' }, h('h3', {}, t('mails.quelleHinzufuegen')),
      h('p', { class: 'muted' }, t('mails.postfaecherRichtenSieIn')));
  }
  const path = h('input', { type: 'text', placeholder: data.inbox, 'aria-label': t('mails.ordner') });
  const folderBtn = h('button', { class: 'btn small', type: 'button', onClick: (e) => create(e.currentTarget, 'ordner', path.value.trim()) }, icon('folder', 14), t('mails.eingangsordnerEinrichten'));
  return h('section', { class: 'panel glass' }, h('h3', {}, t('mails.quelleHinzufuegen')),
    data.found.length ? h('div', { class: 'mail-found' }, data.found.map((f) => {
      const btn = h('button', { class: `btn small${f.configured ? '' : ' primary'}`, type: 'button', disabled: f.configured, onClick: (e) => create(e.currentTarget, f.kind, f.path) }, f.configured ? icon('check', 14) : icon('plus', 14), f.configured ? t('mails.eingerichtet') : t('mails.einrichten'));
      return h('div', { class: 'mail-found-row' }, h('span', { class: 'mail-source-icon' }, icon(KIND_ICON[f.kind] || 'mail', 17)),
        h('div', {}, h('strong', {}, f.label), h('span', { class: 'muted small mono' }, f.path), f.hint ? h('span', { class: 'small mail-hint' }, f.hint) : null), btn);
    })) : h('p', { class: 'muted' }, t('mails.aufHatGisWeder', { host: data.host })),
    h('div', { class: 'mail-found-row' }, h('span', { class: 'mail-source-icon' }, icon('folder', 17)),
      h('div', {}, h('strong', {}, t('mails.eingangsordner')), h('span', { class: 'muted small' }, t('mails.mailsAusJedemProgramm')), path), folderBtn));
}

function whyPanel(data) {
  return h('section', { class: 'panel glass mail-why' }, h('h3', {}, icon('shield', 16), t('mails.soFunktioniertEs')),
    h('ul', {},
      h('li', {}, h('b', {}, t('mails.appleMailMac')), t('mails.liestDieMailsAus')),
      h('li', {}, h('b', {}, t('mails.thunderbirdMacUndPC')), t('mails.liestDiePostfachDateien')),
      h('li', {}, h('b', {}, t('mails.outlookWindows')), t('mails.fragtDasKlassischeOutlook')),
      h('li', {}, h('b', {}, t('mails.gelesenWirdNurAuf')), t('mails.solangeGisLaeuftPapierkorb', { host: data.host })),
      h('li', {}, h('b', {}, t('mails.einordnen2')), data.ai ? t('mails.festeRegelnUndEin') : t('mails.festeRegelnErkennenRechnungen')),
      h('li', {}, h('b', {}, t('mails.privat')), t('mails.ihreMailsSiehtNur'))));
}
