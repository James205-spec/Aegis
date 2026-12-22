// OSINT → Tiefenrecherche mit lokaler KI: baut auf einer fertigen Recherche auf und sucht Minuten bis Stunden weiter.
// Beim Anlegen („Danach tief recherchieren“), in jeder Recherche (Stand, Plan, Verlauf, Bericht) und als Übersicht.
// i18n: all texts from the catalog
import { del, get, post } from '../api.js';
import { clear, confirmDialog, h, icon, markdown, modal, relTime, toast, whenDropdownsClosed } from '../ui.js';
import { fromServer, locale, t } from '../i18n.js';

if (!document.getElementById('osint-deep-css')) {
  document.head.append(h('link', { id: 'osint-deep-css', rel: 'stylesheet', href: '/static/css/osint-deep.css' }));
}

export const DEEP_KINDS = ['company', 'domain', 'personcheck'];
const CHOICES = [30, 60, 120, 240, 480, 720];
const STATUS_CLASS = { wartet: 'pending', laeuft: 'running', fertig: 'ok', abgebrochen: '', fehler: 'failed' };
export const durationLabel = (m) => (m < 60 ? t('osintdeep.min', { m }) : t('osintdeep.std', { v1: m / 60 }));
const minutes = (value) => {
  const m = Math.round(value);
  return m < 60 ? t('osintdeep.min', { m }) : t('osintdeep.std2', { floor: Math.floor(m / 60), v2: m % 60 ? t('osintdeep.min2', { v1: m % 60 }) : '' }).trim();
};
const isRunning = (item) => ['laeuft', 'wartet'].includes(item?.status);

// Phase name the server sends while the deep research waits for the computer.
const WAITING_FOR_COMPUTER = 'wartet auf Rechner';
// Subtitle line the server writes into German reports; it is cut before the report is shown.
const REPORT_SUBTITLE = /^\*(?:Tiefenrecherche mit|Zwischenstand der)[^\n]*\*\n+/;

function chips(value, onPick, label = t('osintdeep.dauer')) {
  return h('div', { class: 'filter-chips od-chips', role: 'group', 'aria-label': label }, CHOICES.map((m) => h('button', {
    type: 'button', class: `filter-chip ${value === m ? 'on' : ''}`, 'aria-pressed': String(value === m), onClick: () => onPick(m),
  }, durationLabel(m))));
}

function readyNote(deep) {
  if (deep?.ready) return null;
  return h('p', { class: 'note warn od-note' }, icon('alert', 14), h('span', {}, deep?.reason ? fromServer('osintdeep.reason.noLocalModel', deep.reason) : t('osintdeep.dieTiefenrechercheIstNicht'), ' '),
    /Modell/.test(deep?.reason || '') ? h('a', { href: '#/lokal' }, t('osintdeep.zurLokalenKI')) : /Suchdienst|Websuche/.test(deep?.reason || '') ? h('a', { href: '#/einstellungen' }, t('osintdeep.zuDenEinstellungen')) : null);
}

/** Schalter im Formular „Neue Recherche“: danach automatisch tief recherchieren. */
export function deepOption(meta) {
  const deep = meta.deep || {};
  const state = { on: false, minutes: 120 };
  const box = h('div', { class: 'od-option' });
  const question = h('input', { type: 'text', maxlength: 300, placeholder: t('osintdeep.optionalLeitfrageZB'), 'aria-label': t('osintdeep.leitfrageDerTiefenrecherche') });
  function draw() {
    const check = h('input', { type: 'checkbox', checked: state.on, disabled: !deep.ready, onChange: (e) => { state.on = e.target.checked; draw(); } });
    clear(box,
      h('label', { class: 'check-row' }, check, h('span', {},
        h('strong', {}, icon('spark', 14), t('osintdeep.danachTiefenrechercheMitLokaler')),
        h('small', {}, t('osintdeep.wennDiePruefungFertig', { v1: deep.model ? ` (${deep.model})` : '' })))),
      readyNote(deep),
      state.on ? h('div', { class: 'od-option-more' }, chips(state.minutes, (m) => { state.minutes = m; draw(); }), question) : null);
  }
  draw();
  return {
    el: box,
    /** Für POST /osint/cases: {deep_minutes, deep_question} oder nichts. */
    value: () => (state.on ? { deep_minutes: state.minutes, ...(question.value.trim() ? { deep_question: question.value.trim() } : {}) } : {}),
  };
}

function statusBadge(item) {
  return h('span', { class: `badge od-status ${STATUS_CLASS[item.status] || ''}` }, item.status === 'laeuft' ? h('span', { class: 'od-pulse' }) : null,
    item.stopping && item.status === 'laeuft' ? t('osintdeep.schreibtBericht') : item.phase === WAITING_FOR_COMPUTER ? t('osintdeep.wartetAufRechner') : item.status_label);
}
function counts(item) {
  const c = item.counts;
  return h('div', { class: 'od-counts small' },
    h('span', {}, icon('list', 13), t('osintdeep.subquestions', { answered: c.answered, questions: c.questions })),
    h('span', {}, icon('search', 13), t('osintdeep.suchen', { searches: c.searches })),
    h('span', {}, icon('doc', 13), t('osintdeep.seitenGelesen', { pages: c.pages })),
    h('span', { class: c.notes ? 'od-count-notes' : '' }, icon('pen', 13), t('osintdeep.funde', { notes: c.notes })),
    h('span', {}, icon('book', 13), t('osintdeep.quellen', { sources: c.sources })),
    h('span', {}, icon('clock', 13), t('osintdeep.minutesOf', { used: minutes(item.used_minutes), budget: minutes(item.budget_minutes) })));
}
const progressBar = (item) => h('div', { class: `od-bar ${item.status}`, role: 'progressbar', 'aria-valuenow': item.progress, 'aria-valuemin': 0, 'aria-valuemax': 100 }, h('i', { style: { width: `${item.progress}%` } }));

function saveToKb(item) {
  get('/kb').then((kbs) => {
    const select = h('select', {}, kbs.map((kb) => h('option', { value: kb.id }, kb.name)));
    modal({
      title: t('osintdeep.inWissensdatenbankAblegen'),
      body: kbs.length ? h('div', {}, h('p', { class: 'muted' }, t('osintdeep.derBerichtLandetAls')), h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('osintdeep.datenbank')), select))
        : h('p', { class: 'muted' }, t('osintdeep.esGibtNochKeine')),
      actions: kbs.length ? [{ label: t('osintdeep.ablegen'), kind: 'primary', run: async () => {
        try { const saved = await post(`/osint/tiefenrecherche/${item.id}/ablegen`, { kb_id: select.value }); toast(t('osintdeep.abgelegtIn', { kb_name: saved.kb_name }), 'ok'); } catch (error) { toast(error.message, 'error'); return false; }
        return true;
      } }] : [],
    });
  }).catch((error) => toast(error.message, 'error'));
}

/** Funde der Tiefenrecherche – laufend festgehalten, je Teilfrage, jeder mit Quelle. */
function findingsBlock(item, open = false) {
  const notes = item.notes || [];
  if (!notes.length) {
    return item.status === 'laeuft' ? h('p', { class: 'muted small od-nofind' }, icon('pen', 13), t('osintdeep.nochKeineFundeSobald')) : null;
  }
  const sources = new Map((item.sources || []).map((s) => [s.n, s]));
  const plan = item.plan || [];
  const cite = (n) => {
    const s = sources.get(n);
    return s ? h('a', { class: 'od-src', href: s.url, target: '_blank', rel: 'noopener noreferrer', title: s.title || s.url }, `[${n}] ${(() => { try { return new URL(s.url).hostname.replace(/^www\./, ''); } catch { return ''; } })()}`) : h('span', { class: 'od-src' }, `[${n}]`);
  };
  const line = (n) => h('li', { class: n.quote ? 'quote' : '' }, h('span', {}, n.quote ? `„${n.text.replace(/^„|“$/g, '')}“` : n.text), ' ', cite(n.src));
  const latest = notes.slice(-6).reverse();
  const groups = [...new Set(notes.map((n) => n.q))].map((q) => [plan[q]?.q || t('osintdeep.weitereFunde'), notes.filter((n) => n.q === q)]);
  return h('div', { class: 'od-finds' },
    h('h4', {}, icon('pen', 14), t('osintdeep.fundeBisher', { notesCount: notes.length }), h('small', { class: 'muted' }, t('osintdeep.stehenSchonImBericht'))),
    h('ul', { class: 'od-find-list' }, latest.map(line)),
    notes.length > latest.length || open ? h('details', { class: 'od-find-all', open: open || undefined },
      h('summary', {}, t('osintdeep.alleFundeNachTeilfrage', { notesCount: notes.length })),
      groups.map(([q, list]) => h('div', { class: 'od-find-group' }, h('strong', {}, q), h('ul', { class: 'od-find-list' }, list.map(line))))) : null);
}

/** Bereich „Tiefenrecherche“ in einer Recherche. `update(data)` übernimmt einen neuen Stand der Recherche. */
export function deepPanel(initial, meta) {
  if (!DEEP_KINDS.includes(initial.kind)) return null;
  const root = h('div', { class: 'od' });
  const state = { data: initial, items: initial.deep || [], form: false, question: '', minutes: 120, shown: '', timer: 0 };

  function schedule() {
    clearTimeout(state.timer);
    const live = state.items.find(isRunning);
    if (!live) return;
    state.timer = setTimeout(() => whenDropdownsClosed(async () => {
      if (!root.isConnected) return;
      if (document.visibilityState !== 'visible') { schedule(); return; }
      try {
        const fresh = await get(`/osint/tiefenrecherche/${live.id}`);
        state.items = state.items.map((item) => (item.id === fresh.id ? fresh : item));
        whenDropdownsClosed(draw);
      } catch { /* nächster Versuch */ }
      schedule();
    }), 2500);
  }

  async function start(event) {
    const button = event.currentTarget;
    button.disabled = true;
    try {
      const item = await post(`/osint/cases/${state.data.id}/tiefenrecherche`, { question: state.question, minutes: state.minutes });
      state.items = [item, ...state.items];
      state.form = false; state.question = ''; state.shown = '';
      toast(t('osintdeep.dieTiefenrechercheLaeuftGis'), 'ok');
      draw(); schedule();
    } catch (error) { toast(error.message, 'error'); button.disabled = false; }
  }
  async function stop(item, cancel) {
    if (cancel && !(await confirmDialog(t('osintdeep.tiefenrechercheAbbrechen'), t('osintdeep.sieEndetOhneBericht'), t('common.cancel')))) return;
    try {
      const fresh = await post(`/osint/tiefenrecherche/${item.id}/stopp`, { cancel });
      state.items = state.items.map((i) => (i.id === fresh.id ? { ...i, ...fresh } : i));
      toast(cancel ? t('osintdeep.abgebrochen') : t('osintdeep.dieSucheEndetDer'));
      draw(); schedule();
    } catch (error) { toast(error.message, 'error'); }
  }
  async function remove(item) {
    if (!(await confirmDialog(t('osintdeep.tiefenrechercheLoeschen'), t('osintdeep.berichtNotizenUndVerlauf')))) return;
    try { await del(`/osint/tiefenrecherche/${item.id}`); state.items = state.items.filter((i) => i.id !== item.id); state.shown = ''; toast(t('osintdeep.geloescht')); draw(); } catch (error) { toast(error.message, 'error'); }
  }

  function startForm(compact) {
    const deep = meta.deep || {};
    const input = h('input', { type: 'text', maxlength: 2000, value: state.question, placeholder: t('osintdeep.optionalLeitfrageSonstWas', { target: state.data.target }), 'aria-label': t('osintdeep.leitfrage'), onInput: (e) => { state.question = e.target.value; } });
    const error = state.data.options?.deep_error;
    return h('section', { class: `panel glass od-start ${compact ? 'compact' : ''}` },
      h('h3', {}, icon('spark', 17), t('osintdeep.tiefenrechercheMitLokalerKI')),
      h('p', { class: 'muted small od-lead' }, t('osintdeep.bautAufDieserPruefung')),
      error && !state.items.length ? h('p', { class: 'note warn od-note' }, icon('alert', 14), t('osintdeep.automatischerStartGingNicht', { error })) : null,
      readyNote(deep),
      h('div', { class: 'od-form' }, input,
        h('div', { class: 'od-form-row' }, chips(state.minutes, (m) => { state.minutes = m; draw(); }, t('osintdeep.zeitbudget')),
          h('button', { class: 'btn primary', type: 'button', disabled: !deep.ready, onClick: start }, icon('play', 15), t('osintdeep.tiefenrechercheStarten')),
          state.items.length ? h('button', { class: 'btn ghost small', type: 'button', onClick: () => { state.form = false; draw(); } }, t('common.cancel')) : null)),
      h('p', { class: 'small muted od-foot' }, icon('shield', 13), t('osintdeep.rechnetMitDemLokalen', { v1: deep.model ? ` ${deep.model}` : '' })));
  }

  function livePanel(item) {
    const plan = item.plan || [];
    return h('section', { class: `panel glass od-live ${item.status}` },
      h('h3', {}, icon('spark', 17), t('osintdeep.tiefenrechercheMitLokalerKI')),
      h('div', { class: 'od-top' }, statusBadge(item), h('span', { class: 'tag' }, icon('cpu', 12), item.model),
        h('span', { class: 'small muted' }, item.status === 'wartet' ? t('osintdeep.wartetAufDenStart') : t('osintdeep.started', { when: relTime(item.started_at || item.created_at) }))),
      h('p', { class: 'od-q' }, item.question),
      progressBar(item),
      counts(item),
      item.current ? h('p', { class: 'small od-now' }, icon('spark', 13), item.current) : null,
      findingsBlock(item),
      h('div', { class: 'od-cols' },
        h('div', {}, h('h4', {}, t('osintdeep.teilfragen')),
          plan.length ? h('ol', { class: 'od-plan' }, plan.map((p) => h('li', { class: p.status },
            h('span', { class: 'od-mark' }, p.status === 'fertig' ? icon('check', 12) : p.status === 'laeuft' ? h('span', { class: 'od-pulse' }) : null),
            h('span', {}, p.q, p.depth > 1 ? h('small', { class: 'muted' }, t('osintdeep.nachrecherchiert')) : null, p.notes ? h('small', { class: 'muted' }, t('osintdeep.notizen', { notes: p.notes })) : null))))
            : h('p', { class: 'muted small' }, item.status === 'wartet' ? t('osintdeep.startetSobaldDieLaufende') : t('osintdeep.derPlanEntsteht'))),
        h('div', {}, h('h4', {}, t('osintdeep.verlauf')),
          h('ul', { class: 'od-log small' }, (item.log || []).slice(-10).reverse().map((entry) => h('li', {},
            h('time', {}, new Date(entry.ts * 1000).toLocaleTimeString(locale(), { hour: '2-digit', minute: '2-digit' })), h('span', {}, entry.text)))))),
      h('div', { class: 'od-actions' },
        item.status === 'laeuft' && !item.stopping ? h('button', { class: 'btn small', type: 'button', onClick: () => stop(item, false) }, icon('pen', 14), t('osintdeep.jetztBerichtSchreiben')) : null,
        h('button', { class: 'btn ghost small', type: 'button', onClick: () => stop(item, true) }, icon('stop', 14), t('common.cancel'))));
  }

  function reportPanel(item) {
    const sources = new Map((item.sources || []).map((s) => [s.n, s]));
    const interim = !item.report;
    const body = (item.report || item.draft || '').replace(/^# .*\n+/, '').replace(REPORT_SUBTITLE, '')
      .replace(/\n## Quellen\n[\s\S]*?(?=\n## Gelesen|\n\*Automatisch|\n\*Zwischenstand|$)/, '\n');
    const report = h('div', { class: 'md od-report', html: markdown(body, new Set(sources.keys())) });
    report.addEventListener('click', (event) => {
      const cite = event.target.closest('.cite');
      if (cite) window.open(sources.get(Number(cite.dataset.cite))?.url, '_blank', 'noopener');
    });
    const older = state.items.filter((i) => i.id !== item.id);
    return h('section', { class: 'panel glass od-done' },
      h('h3', {}, icon('spark', 17), t('osintdeep.tiefenrechercheMitLokalerKI')),
      h('div', { class: 'od-top' }, statusBadge(item), item.early ? h('span', { class: 'tag' }, t('osintdeep.vorzeitigBeendet')) : null,
        h('span', { class: 'tag' }, icon('cpu', 12), item.model), h('span', { class: 'small muted' }, `${relTime(item.finished_at || item.created_at)} · ${minutes(item.used_minutes)}`)),
      h('p', { class: 'od-q' }, item.question),
      counts(item),
      interim ? h('p', { class: 'note warn od-note' }, icon('alert', 14), h('span', {}, item.status === 'fehler' ? t('osintdeep.derBerichtWurdeNicht', { v1: item.error ? ` (${item.error})` : '' }) : '', t('osintdeep.dasIstDerZwischenstand'))) : null,
      report,
      sources.size ? h('details', { class: 'od-sources' }, h('summary', {}, icon('book', 14), t('osintdeep.quellenDerTiefenrecherche', { size: sources.size })),
        h('ol', {}, [...sources.values()].map((s) => h('li', { value: s.n }, h('a', { href: s.url, target: '_blank', rel: 'noopener noreferrer' }, s.title || s.url), h('small', { class: 'muted block' }, s.url))))) : null,
      h('div', { class: 'od-actions' },
        h('a', { class: 'btn small', href: `/api/osint/tiefenrecherche/${item.id}/bericht.md`, download: `tiefenrecherche-${item.id}.md` }, icon('download', 14), t('osintdeep.markdown')),
        h('button', { class: 'btn small', type: 'button', onClick: () => saveToKb(item) }, icon('book', 14), t('osintdeep.inWissensdatenbank')),
        h('button', { class: 'btn ghost small', type: 'button', onClick: async () => { try { await navigator.clipboard.writeText(item.report || item.draft); toast(t('osintdeep.kopiert')); } catch { toast(t('osintdeep.kopierenGingNicht'), 'error'); } } }, icon('copy', 14), t('osintdeep.kopieren')),
        h('button', { class: 'btn ghost small', type: 'button', onClick: () => { state.form = true; draw(); } }, icon('plus', 14), t('osintdeep.weitereTiefenrecherche')),
        h('button', { class: 'icon-btn', type: 'button', title: t('osintdeep.tiefenrechercheLoeschen2'), 'aria-label': t('osintdeep.tiefenrechercheLoeschen2'), onClick: () => remove(item) }, icon('trash', 14))),
      older.length ? h('div', { class: 'od-older small' }, h('span', { class: 'muted' }, t('osintdeep.fruehereTiefenrecherchen')),
        older.map((o) => h('button', { type: 'button', class: 'chip-btn', onClick: () => { state.shown = o.id; draw(); } }, `${o.question.slice(0, 50)}${o.question.length > 50 ? '…' : ''} · ${o.status_label}`))) : null);
  }

  function endedLine(item) {
    return h('div', { class: 'od-ended small' }, statusBadge(item), h('span', {}, item.question), item.error ? h('span', { class: 'od-error' }, item.error) : null,
      h('button', { class: 'icon-btn', type: 'button', title: t('common.delete'), 'aria-label': t('osintdeep.tiefenrechercheLoeschen2'), onClick: () => remove(item) }, icon('trash', 13)));
  }

  function draw() {
    const data = state.data;
    if (data.status === 'laeuft') {
      const planned = data.options?.deep_minutes;
      clear(root, planned ? h('section', { class: 'panel glass od-planned' }, icon('spark', 18),
        h('span', {}, h('strong', {}, t('osintdeep.tiefenrechercheFolgt')), t('osintdeep.sobaldDiePruefungFertig', { durationLabel: durationLabel(planned) }))) : null);
      return;
    }
    const live = state.items.find(isRunning);
    const shown = state.items.find((i) => i.id === state.shown) || state.items.find((i) => i.status === 'fertig' && i.report)
      || state.items.find((i) => i.status === 'fehler' && (i.report || i.draft));
    if (live && !state.form) { clear(root, livePanel(live)); return; }
    if (shown && !state.form) { clear(root, reportPanel(shown)); return; }
    const ended = state.items.filter((i) => ['abgebrochen', 'fehler'].includes(i.status)).slice(0, 2);
    const form = startForm(!state.items.length);
    if (ended.length) form.append(...ended.map(endedLine));
    clear(root, form);
  }

  root.update = (data) => {
    const before = state.data.status;
    state.data = data;
    if (data.deep) state.items = data.deep;
    if (before !== data.status || data.deep) { draw(); schedule(); }
  };
  root.stop = () => clearTimeout(state.timer);
  draw();
  schedule();
  return root;
}

/** Reiter „Tiefenrecherchen“ der Übersicht: alle Läufe, jeweils mit Link zur Recherche. */
export async function drawDeepList(box) {
  const data = await get('/osint/tiefenrecherche');
  const items = data.items || [];
  clear(box, h('section', { class: 'panel glass od-list' },
    h('p', { class: 'muted small' }, t('osintdeep.tiefenrecherchenMitLokalerKI')),
    readyNote(data),
    items.length ? h('ul', { class: 'od-list-items' }, items.map((item) => h('li', {},
      h('a', { class: 'od-list-link', href: `#/recherche/${item.case_id}` },
        h('span', { class: 'od-top' }, statusBadge(item), h('strong', {}, item.case_target || t('osintdeep.recherche')), h('span', { class: 'small muted' }, relTime(item.created_at), item.user_name ? ` · ${item.user_name}` : '')),
        h('span', { class: 'od-q' }, item.question),
        isRunning(item) ? progressBar(item) : null,
        counts(item)))))
      : h('p', { class: 'muted' }, t('osintdeep.nochKeineTiefenrecherche'))));
  if (items.some(isRunning)) {
    setTimeout(() => whenDropdownsClosed(() => { if (box.isConnected && box.querySelector('.od-list')) drawDeepList(box).catch(() => {}); }), 3000);
  }
}
