// Befinden: Selbstbeobachtung aus den eigenen Nachrichten und den eigenen Arbeitszeiten – keine Diagnose.
// Gerechnet wird auf dem eigenen Gerät mit festen Wortlisten; nichts davon geht an einen KI-Anbieter.
// i18n: all texts from the catalog
import { del, get, post } from '../api.js';
import { clear, confirmDialog, h, icon, toast } from '../ui.js';
import { fromServer, lazy, locale, t } from '../i18n.js';

const NS = 'http://www.w3.org/2000/svg';
const STATE = lazy(() => ({ gut: t('wellbeing.lighterThanUsual'), ueblich: t('wellbeing.asUsual'), gedrueckt: t('wellbeing.gedrueckterAlsSonst'), belastet: t('wellbeing.deutlichGedrueckter') }));
const MOOD_FACES = { 1: '😞', 2: '🙁', 3: '😐', 4: '🙂', 5: '😊' };
const de = (value, digits = 0) => (value === null || value === undefined ? '–' : Number(value).toLocaleString(locale(), { maximumFractionDigits: digits, minimumFractionDigits: digits }));
const hours = (value) => (value === null || value === undefined ? '–' : t('wellbeing.std', { de: de(value, 1) }));
const day = (ts) => new Date(ts * 1000).toLocaleDateString(locale(), { timeZone: 'UTC', weekday: 'short', day: '2-digit', month: '2-digit' });
const clock = (ts) => new Date(ts * 1000).toLocaleTimeString(locale(), { timeZone: 'UTC', hour: '2-digit', minute: '2-digit' });
const isoDay = (key) => new Date(`${key}T00:00:00Z`).toLocaleDateString(locale(), { timeZone: 'UTC', day: '2-digit', month: '2-digit', year: 'numeric' });

function svg(tag, attrs = {}, ...children) {
  const el = document.createElementNS(NS, tag);
  for (const [key, value] of Object.entries(attrs)) if (value !== null && value !== undefined) el.setAttribute(key, value);
  children.flat().forEach((child) => { if (child) el.append(child instanceof Node ? child : document.createTextNode(String(child))); });
  return el;
}

function frame(weeks, { height = 250, left = 34, right = 14, label }) {
  const width = 780;
  const top = 14;
  const bottom = 26;
  const band = (width - left - right) / Math.max(1, weeks.length);
  const root = svg('svg', { viewBox: `0 0 ${width} ${height}`, role: 'img', 'aria-label': label, class: 'bf-chart' });
  const x = (i) => left + band * (i + 0.5);
  const every = Math.ceil(weeks.length / 9);
  weeks.forEach((week, i) => {
    if (i % every === 0 || i === weeks.length - 1) root.append(svg('text', { x: x(i), y: height - 8, 'text-anchor': 'middle', class: 'bf-axis' }, week.label));
  });
  return { root, width, height, left, right, top, bottom, band, x, plot: height - top - bottom };
}

function scaleLines(f, max, unit, side = 'left') {
  const y = (value) => f.top + f.plot * (1 - value / max);
  [0, 0.5, 1].forEach((part) => {
    const value = max * part;
    if (side === 'left') f.root.append(svg('line', { x1: f.left, x2: f.width - f.right, y1: y(value), y2: y(value), class: 'bf-gridline' }));
    f.root.append(svg('text', { x: side === 'left' ? f.left - 6 : f.width - f.right + 6, y: y(value) + 3, 'text-anchor': side === 'left' ? 'end' : 'start', class: 'bf-axis' }, `${de(value)}${unit}`));
  });
  return y;
}

function linePath(points) {
  let path = '';
  let open = false;
  points.forEach((point) => {
    if (!point) { open = false; return; }
    path += `${open ? 'L' : 'M'}${point[0].toFixed(1)},${point[1].toFixed(1)} `;
    open = true;
  });
  return path;
}

// Stimmungswert je Woche: Linie, eigener üblicher Bereich als Band, gedrückte Wochen hinterlegt, Selbsteinschätzung als Rauten
function moodChart(weeks, baseline) {
  const f = frame(weeks, { label: t('wellbeing.stimmungswertJeWocheAus') });
  const y = scaleLines(f, 100, '');
  weeks.forEach((week, i) => {
    if (week.state === 'gedrueckt' || week.state === 'belastet') {
      f.root.append(svg('rect', { x: f.x(i) - f.band / 2, y: f.top, width: f.band, height: f.plot, class: `bf-phase ${week.state}` }));
    }
  });
  if (baseline !== null && baseline !== undefined) {
    const lowEdge = Math.max(0, baseline - 10);
    const highEdge = Math.min(100, baseline + 10);
    f.root.append(svg('rect', { x: f.left, y: y(highEdge), width: f.width - f.left - f.right, height: y(lowEdge) - y(highEdge), class: 'bf-band' }));
    f.root.append(svg('line', { x1: f.left, x2: f.width - f.right, y1: y(baseline), y2: y(baseline), class: 'bf-baseline' }));
  }
  f.root.append(svg('path', { d: linePath(weeks.map((w, i) => (w.index === null ? null : [f.x(i), y(w.index)]))), class: 'bf-line' }));
  weeks.forEach((week, i) => {
    if (week.index !== null) {
      const dot = svg('circle', { cx: f.x(i), cy: y(week.index), r: 4, class: `bf-dot ${week.state || ''}` });
      dot.append(svg('title', {}, t('wellbeing.wocheAbVon100', { label: week.label, index: week.index, v3: STATE[week.state] || t('wellbeing.nochKeinVergleich'), n: week.n, v5: week.partial ? t('wellbeing.laufendeWoche') : '' })));
      f.root.append(dot);
    }
    if (week.checkin !== null) {
      const cx = f.x(i);
      const cy = y(week.checkin);
      const mark = svg('path', { d: `M${cx},${cy - 5} L${cx + 5},${cy} L${cx},${cy + 5} L${cx - 5},${cy} Z`, class: 'bf-checkin' });
      mark.append(svg('title', {}, t('wellbeing.wocheAbEigeneEinschaetzung', { label: week.label, checkin: week.checkin })));
      f.root.append(mark);
    }
  });
  return h('figure', { class: 'bf-figure' }, f.root, h('figcaption', { class: 'bf-legend' },
    h('span', {}, h('i', { class: 'bf-key line' }), t('wellbeing.ausIhrenNachrichten')),
    baseline !== null && baseline !== undefined ? h('span', {}, h('i', { class: 'bf-key band' }), t('wellbeing.ihrUeblicherBereichUm', { baseline })) : null,
    h('span', {}, h('i', { class: 'bf-key phase' }), t('wellbeing.gedrueckterAlsSonst')),
    weeks.some((w) => w.checkin !== null) ? h('span', {}, h('i', { class: 'bf-key checkin' }), t('wellbeing.ihreEigeneEinschaetzung')) : null));
}

// Belastungsthemen je Woche als gestapelte Säulen
function burdenChart(weeks, categories) {
  const keys = Object.keys(categories).filter((key) => weeks.some((w) => w.cats?.[key]));
  if (!keys.length) return null;
  const totals = weeks.map((w) => keys.reduce((sum, key) => sum + (w.cats?.[key] || 0), 0));
  const max = Math.ceil(Math.max(4, ...totals) / 4) * 4;
  const f = frame(weeks, { height: 220, label: t('wellbeing.belastungsthemenJeWocheIn') });
  const y = scaleLines(f, max, '');
  const bar = Math.min(26, f.band * 0.62);
  weeks.forEach((week, i) => {
    let stack = 0;
    keys.forEach((key) => {
      const count = week.cats?.[key] || 0;
      if (!count) return;
      const rect = svg('rect', { x: f.x(i) - bar / 2, y: y(stack + count), width: bar, height: y(stack) - y(stack + count), class: `bf-cat c${Object.keys(categories).indexOf(key) + 1}` });
      rect.append(svg('title', {}, t('wellbeing.wocheAb', { label: week.label, v2: categories[key], count })));
      f.root.append(rect);
      stack += count;
    });
  });
  return h('figure', { class: 'bf-figure' }, f.root, h('figcaption', { class: 'bf-legend' },
    keys.map((key) => h('span', {}, h('i', { class: `bf-key cat c${Object.keys(categories).indexOf(key) + 1}` }), categories[key]))));
}

// Arbeitsstunden (Säulen) und Stimmungswert (Linie) derselben Woche
function workChart(weeks) {
  const max = Math.max(50, Math.ceil(Math.max(...weeks.map((w) => w.hours || 0)) / 10) * 10);
  const f = frame(weeks, { right: 34, label: t('wellbeing.arbeitsstundenUndStimmungswertJe') });
  const yHours = scaleLines(f, max, ' h');
  const yMood = scaleLines(f, 100, '', 'right');
  const bar = Math.min(26, f.band * 0.62);
  weeks.forEach((week, i) => {
    if (!week.hours) return;
    const rect = svg('rect', { x: f.x(i) - bar / 2, y: yHours(week.hours), width: bar, height: yHours(0) - yHours(week.hours), rx: 3, class: `bf-hours ${week.partial ? 'partial' : ''}` });
    rect.append(svg('title', {}, t('wellbeing.wocheAbStundenAn', { label: week.label, de: de(week.hours, 1), work_days: week.work_days, v4: week.partial ? t('wellbeing.laufendeWoche2') : '' })));
    f.root.append(rect);
  });
  f.root.append(svg('path', { d: linePath(weeks.map((w, i) => (w.index === null ? null : [f.x(i), yMood(w.index)]))), class: 'bf-line' }));
  weeks.forEach((week, i) => {
    if (week.index === null) return;
    const dot = svg('circle', { cx: f.x(i), cy: yMood(week.index), r: 3.5, class: `bf-dot ${week.state || ''}` });
    dot.append(svg('title', {}, t('wellbeing.wocheAbStimmungswert', { label: week.label, index: week.index })));
    f.root.append(dot);
  });
  return h('figure', { class: 'bf-figure' }, f.root, h('figcaption', { class: 'bf-legend' },
    h('span', {}, h('i', { class: 'bf-key hours' }), t('wellbeing.arbeitsstundenLinks')), h('span', {}, h('i', { class: 'bf-key line' }), t('wellbeing.stimmungswertRechts'))));
}

function helpPanel(help, urgent = false) {
  return h('section', { class: `panel glass bf-help ${urgent ? 'urgent' : ''}`, 'aria-label': t('wellbeing.hilfeFinden') },
    h('h3', {}, icon('phone', 16), urgent ? t('wellbeing.sieMuessenDaNicht') : t('wellbeing.wennEsIhnenSchlecht')),
    urgent ? h('p', {}, t('wellbeing.inIhrenNachrichtenDer'))
      : h('p', { class: 'muted' }, t('wellbeing.sprechenSieMitEinem')),
    h('ul', { class: 'bf-help-list' }, help.map((item) => h('li', {},
      h('a', { class: 'bf-help-number', href: `tel:${item.tel}` }, item.contact),
      h('div', {}, h('strong', {}, fromServer(`wellbeing.help.${item.tel}.name`, item.name)), h('span', { class: 'muted small' }, fromServer(`wellbeing.help.${item.tel}.text`, item.text)))))));
}

function switchField(label, help, checked, onChange, disabled = false) {
  const input = h('input', { type: 'checkbox', role: 'switch', 'aria-label': label, checked, disabled });
  input.addEventListener('change', () => onChange(input.checked, input));
  return h('div', { class: 'field switch-field' }, h('div', {}, h('span', { class: 'field-label' }, label), h('span', { class: 'field-help' }, help)),
    h('label', { class: 'switch' }, input, h('i', {})));
}

// --- Zustimmung -------------------------------------------------------------------------------
function consentView(main, data, head, reload) {
  const check = h('input', { type: 'checkbox', id: 'bf-consent' });
  const button = h('button', { class: 'btn primary', type: 'button', disabled: true, onClick: async () => {
    try { await post('/whatsapp/befinden/zustimmung', { consent: true }); reload(); } catch (error) { toast(error.message, 'error'); }
  } }, t('wellbeing.einverstandenUndStarten'));
  check.addEventListener('change', () => { button.disabled = !check.checked; });
  clear(main, h('div', { class: 'page wa-page' }, head,
    h('section', { class: 'panel glass bf-consent' },
      h('h3', {}, icon('shield', 16), t('wellbeing.bevorEsLosgeht')),
      h('p', {}, t('wellbeing.dieserBereichZeigtWie')),
      h('ul', { class: 'bf-points' },
        h('li', {}, icon('check', 15), h('span', {}, h('strong', {}, t('wellbeing.nurIhreEigenenNachrichten')), t('wellbeing.wasAndereSchreibenWertet'))),
        h('li', {}, icon('check', 15), h('span', {}, h('strong', {}, t('wellbeing.ohneKIAnbieter')), t('wellbeing.gisZaehltMitFesten'))),
        h('li', {}, icon('check', 15), h('span', {}, h('strong', {}, t('wellbeing.nurFuerSie')), t('wellbeing.dieDatenLiegenVerschluesselt'))),
        h('li', {}, icon('check', 15), h('span', {}, h('strong', {}, t('wellbeing.arbeitszeitenNurWennSie')), t('wellbeing.ihrIPhoneMeldetDann'))),
        h('li', {}, icon('check', 15), h('span', {}, h('strong', {}, t('wellbeing.jederzeitZuruecknehmbar')), t('wellbeing.mitEinemKlickIst')))),
      h('label', { class: 'bf-consent-check', for: 'bf-consent' }, check, h('span', {}, t('wellbeing.ichMoechteDassGis'))),
      h('div', {}, button)),
    helpPanel(data.help)));
}

// --- Seite -------------------------------------------------------------------------------------
export async function renderBefinden(main, pageHead) {
  const reload = () => renderBefinden(main, pageHead);
  const data = await get('/whatsapp/befinden');
  const head = pageHead('befinden', t('wellbeing.wieGehtEsMir'), t('wellbeing.selbstbeobachtungAusIhrenEigenen'));
  if (!data.allowed) {
    clear(main, h('div', { class: 'page wa-page' }, head, h('div', { class: 'empty glass' }, icon('lock', 28), h('h2', {}, t('wellbeing.nichtFreigegeben')),
      h('p', {}, t('wellbeing.einAdministratorKannDen')))));
    return null;
  }
  if (!data.consent) { consentView(main, data, head, reload); return null; }

  const act = async (work, message) => {
    try { const result = await work(); if (message) toast(message); await reload(); return result; } catch (error) { toast(error.message, 'error'); return null; }
  };
  const current = data.current || {};
  const weeks = data.weeks || [];
  const hasMood = weeks.some((w) => w.index !== null);
  const hasWork = weeks.some((w) => w.hours);

  // Stand
  const status = h('section', { class: `panel glass bf-status ${current.state || ''}` },
    h('span', { class: 'kpi-label' }, t('wellbeing.ausIhrenNachrichten2')),
    h('h2', {}, current.label || t('wellbeing.nochKeinWert')),
    h('p', { class: 'muted' }, current.text || ''),
    current.index !== null && current.index !== undefined ? h('div', { class: 'bf-gauge' },
      h('div', { class: 'bf-gauge-track' },
        data.baseline !== null ? h('span', { class: 'bf-gauge-band', style: { left: `${Math.max(0, data.baseline - 10)}%`, width: `${Math.min(100, data.baseline + 10) - Math.max(0, data.baseline - 10)}%` } }) : null,
        h('span', { class: 'bf-gauge-mark', style: { left: `${current.index}%` } })),
      h('div', { class: 'bf-gauge-scale small muted' }, h('span', {}, t('wellbeing.gedrueckt')), h('span', {}, t('wellbeing.wochenwertVon100', { index: current.index })), h('span', {}, t('wellbeing.light')))) : null,
    h('p', { class: 'small muted' }, data.empty ? t('wellbeing.nochKeineEigenenNachrichten') : t('wellbeing.eigeneNachrichtenStand', { de: de(data.messages), isoDay: isoDay(new Date(data.as_of * 1000).toISOString().slice(0, 10)) })));

  // Selbsteinschätzung
  const note = h('input', { type: 'text', maxlength: '500', placeholder: t('wellbeing.notizFuerSieSelbst'), 'aria-label': t('wellbeing.notiz'), value: data.today?.note || '' });
  const checkin = h('section', { class: 'panel glass bf-checkin-card' },
    h('h3', {}, icon('pen', 16), t('wellbeing.wieGehtEsIhnen')),
    h('div', { class: 'bf-moods', role: 'group', 'aria-label': t('wellbeing.heutigeStimmung') }, Object.entries(data.moods).map(([value, label]) => h('button', {
      type: 'button', class: `bf-mood ${data.today?.mood === Number(value) ? 'active' : ''}`, 'aria-pressed': String(data.today?.mood === Number(value)), title: label,
      onClick: () => act(() => post('/whatsapp/befinden/checkin', { mood: Number(value), note: note.value }), t('wellbeing.notiert')),
    }, h('span', { 'aria-hidden': 'true' }, MOOD_FACES[value]), h('small', {}, label)))),
    note,
    h('p', { class: 'small muted' }, t('wellbeing.ihreEigeneEinschaetzungZaehlt')));

  // Vorschläge
  const hints = data.hints?.length ? h('section', { class: 'panel glass' },
    h('h3', {}, icon('spark', 16), t('wellbeing.wasJetztHelfenKann')),
    h('ul', { class: 'wa-hint-list' }, data.hints.map((hint) => h('li', { class: `wa-hint bf-hint ${hint.key}` },
      h('span', { class: 'bf-hint-icon' }, icon(hint.icon || 'spark', 17)),
      h('div', {}, h('strong', {}, hint.title), h('p', { class: 'muted small' }, hint.text)),
      h('div', { class: 'wa-hint-actions' },
        hint.contact_id ? h('a', { class: 'btn ghost small', href: `#/whatsapp/kontakt/${hint.contact_id}` }, t('wellbeing.zumKontakt')) : null,
        hint.link ? h('a', { class: 'btn ghost small', href: hint.link }, t('common.open')) : null))))) : null;

  // Verlauf
  const timeline = h('section', { class: 'panel glass' },
    h('h3', {}, icon('chart', 16), t('wellbeing.verlaufUeberDieWochen')),
    hasMood ? moodChart(weeks, data.baseline) : h('p', { class: 'muted' }, t('wellbeing.nochZuWenigeEigene')),
    h('details', { class: 'wa-formula' }, h('summary', {}, t('wellbeing.wieDerWochenwertEntsteht')),
      h('p', { class: 'small muted' }, t('wellbeing.gisZaehltInIhren'))));
  const burden = hasMood ? burdenChart(weeks, data.categories) : null;
  const topics = burden ? h('section', { class: 'panel glass' },
    h('h3', {}, icon('layers', 16), t('wellbeing.welcheThemenAuftauchen')), burden,
    data.signals?.length ? h('div', { class: 'tag-cloud' }, data.signals.filter((s) => s.recent).map((s) => h('span', { class: 'tag wa-count' }, h('b', {}, s.label), t('wellbeing.in30Tagen', { recent: s.recent })))) : null) : null;

  const phases = data.phases?.length ? h('section', { class: 'panel glass' },
    h('h3', {}, icon('calendar', 16), t('wellbeing.gedrueckterePhasen')),
    h('ul', { class: 'bf-phases' }, data.phases.map((phase) => h('li', {},
      h('strong', {}, `${t('wellbeing.fromTo', { from: isoDay(phase.from), to: isoDay(phase.to) })}${phase.current ? t('wellbeing.haeltAn') : ''}`),
      h('span', { class: 'muted small' }, t('wellbeing.wochenHaeufig', { weeks: phase.weeks, v2: phase.topics.join(', ') || '–', v3: phase.hours !== null ? t('wellbeing.imSchnittArbeitsstundenJe', { de: de(phase.hours, 1) }) : '' })))))) : null;

  // Einschätzung vom lokalen Modell (nur im Lokal-Modus – nie über einen Cloud-Anbieter)
  const localAi = data.local_ai || {};
  const reflectOut = h('div', { class: 'bf-reflect-out' });
  const reflectPanel = h('section', { class: 'panel glass bf-reflect' },
    h('h3', {}, icon('cpu', 16), t('wellbeing.einordnungVomLokalenModell')),
    localAi.active ? h('div', {},
      h('p', { class: 'muted' }, t('wellbeing.dasModellLaeuftAuf', { v1: localAi.model || '' })),
      h('button', { class: 'btn primary small', type: 'button', onClick: async (event) => {
        const button = event.currentTarget;
        button.disabled = true;
        clear(reflectOut, h('p', { class: 'muted small' }, t('wellbeing.dasLokaleModellSchreibt')));
        try {
          const result = await post('/whatsapp/befinden/lokal');
          clear(reflectOut, h('blockquote', { class: 'bf-reflect-text' }, ...result.text.split(/\n{2,}/).map((part) => h('p', {}, part))),
            h('p', { class: 'small muted' }, t('wellbeing.geschriebenVonAufIhrem', { model: result.model })));
        } catch (error) { clear(reflectOut); toast(error.message, 'error'); } finally { button.disabled = false; }
      } }, icon('spark', 14), t('wellbeing.einordnungSchreibenLassen')),
      reflectOut)
      : h('p', { class: 'muted' }, t('wellbeing.imLokalModusKann'),
        h('a', { href: '#/lokal' }, t('wellbeing.lokaleKIEinrichten')), '.'));

  // Arbeitszeit
  const work = data.work || {};
  const compare = data.compare || {};
  const dayInput = h('input', { type: 'date', 'aria-label': t('wellbeing.tag'), value: new Date().toLocaleDateString('sv-SE') });
  const startInput = h('input', { type: 'time', 'aria-label': t('wellbeing.beginn'), value: '08:00' });
  const endInput = h('input', { type: 'time', 'aria-label': t('wellbeing.ende'), value: '17:00' });
  const workPanel = h('section', { class: 'panel glass' },
    h('h3', {}, icon('clock', 16), t('wellbeing.arbeitszeitUndStimmung')),
    h('div', { class: 'wa-kpis bf-kpis' },
      h('div', { class: 'kpi' }, h('span', { class: 'kpi-label' }, t('wellbeing.dieseWoche')), h('strong', { class: 'kpi-value' }, hours(work.this_week)), work.open ? h('span', { class: 'trend' }, t('wellbeing.seitUhrBeiDer', { clock: clock(work.open.start_ts) })) : null),
      h('div', { class: 'kpi' }, h('span', { class: 'kpi-label' }, t('wellbeing.letzteWoche')), h('strong', { class: 'kpi-value' }, hours(work.last_week))),
      h('div', { class: 'kpi' }, h('span', { class: 'kpi-label' }, t('wellbeing.beiIhnenUeblich')), h('strong', { class: 'kpi-value' }, hours(work.median_hours)), h('span', { class: 'trend' }, work.weeks ? t('wellbeing.ausWochen', { weeks: work.weeks }) : t('wellbeing.nochKeineVolleWoche')))),
    hasWork ? workChart(weeks) : h('p', { class: 'muted' }, t('wellbeing.nochKeineArbeitszeitenSchalten')),
    h('div', { class: `note bf-compare ${compare.enough ? '' : 'pending'}` }, icon('info', 14), h('div', {},
      h('span', {}, compare.text),
      compare.facts?.length ? h('div', { class: 'bf-facts' }, compare.facts.map((fact) => h('span', {}, `${fact.label}: `, h('b', {}, t('wellbeing.stimmungswert', { value: fact.value })), t('wellbeing.wochen', { weeks: fact.weeks })))) : null,
      !compare.enough ? h('span', { class: 'small muted' }, t('wellbeing.bisherVonWochen', { n: compare.n, needed: compare.needed })) : null)),
    h('details', { class: 'bf-sessions' }, h('summary', {}, t('wellbeing.erfassteZeitenUndNachtragen', { de: de(work.count) })),
      h('div', { class: 'bf-add' }, dayInput, startInput, h('span', { class: 'muted' }, t('wellbeing.to')), endInput,
        h('button', { class: 'btn small', type: 'button', onClick: () => act(() => post('/whatsapp/befinden/arbeit', { day: dayInput.value, start: startInput.value, end: endInput.value }), t('wellbeing.arbeitszeitEingetragen')) }, icon('plus', 14), t('wellbeing.eintragen'))),
      work.sessions?.length ? h('ul', { class: 'bf-session-list' }, work.sessions.map((item) => h('li', {},
        h('span', {}, day(item.start_ts)), h('span', {}, `${clock(item.start_ts)}–${clock(item.end_ts)}`), h('b', {}, hours(item.hours)),
        h('span', { class: 'tag' }, item.source === 'iphone' ? 'iPhone' : t('wellbeing.vonHand')),
        h('button', { class: 'icon-btn', type: 'button', title: t('wellbeing.dieseZeitLoeschen'), 'aria-label': t('wellbeing.arbeitszeitVomLoeschen', { day: day(item.start_ts) }), onClick: () => act(() => del(`/whatsapp/befinden/arbeit/${item.id}`)) }, icon('trash', 14))))) : null));

  // iPhone
  const setup = h('div', { class: 'bf-setup' });
  const showSetup = (result) => {
    const base = (data.server_url || (window.aegisDesktop ? '' : location.origin)).replace(/\/$/, '');
    const url = (path) => `${base || 'https://IHR-PI'}${path}`;
    const row = (label, value) => {
      const input = h('input', { type: 'text', readonly: true, value, 'aria-label': label, onFocus: (event) => event.target.select() });
      return h('div', { class: 'bf-url' }, h('span', { class: 'field-label' }, label), h('div', {}, input,
        h('button', { class: 'btn ghost small', type: 'button', onClick: async () => { try { await navigator.clipboard.writeText(value); toast(t('wellbeing.kopiert')); } catch { input.select(); } } }, icon('copy', 14), t('wellbeing.kopieren'))));
    };
    clear(setup,
      h('p', { class: 'note warn' }, icon('key', 14), h('span', {}, t('wellbeing.dieseAdressenEnthaltenIhren'))),
      row(t('wellbeing.adresseFuerAnkunft'), url(result.paths.ankunft)), row(t('wellbeing.adresseFuerVerlassen'), url(result.paths.abfahrt)),
      !base ? h('p', { class: 'note warn' }, icon('alert', 14), h('span', {}, t('wellbeing.dieMacAppIst'))) : null,
      h('ol', { class: 'bf-steps' },
        h('li', {}, t('wellbeing.aufDemIPhoneDie')),
        h('li', {}, t('wellbeing.alsOrtIhreArbeitsadresse')),
        h('li', {}, t('wellbeing.aktionInhalteVonURL')),
        h('li', {}, t('wellbeing.dasGanzeNochEinmal')),
        h('li', {}, t('wellbeing.dasIPhoneMussIhren'))));
  };
  const tracking = h('section', { class: 'panel glass' },
    h('h3', {}, icon('phone', 16), t('wellbeing.arbeitszeitVomIPhoneErfassen')),
    h('p', { class: 'muted' }, t('wellbeing.ihrIPhoneErkenntSelbst')),
    switchField(t('wellbeing.meldungenVomIPhoneAnnehmen'), data.tracking.enabled ? t('wellbeing.eingeschaltetSeitAusschaltenMacht', { v1: new Date(data.tracking.since * 1000).toLocaleDateString(locale()) }) : t('wellbeing.ausgeschaltetGisNimmtKeine'),
      data.tracking.enabled, async (on, input) => {
        try {
          const result = await post('/whatsapp/befinden/standort', { enabled: on });
          if (on) { showSetup(result); input.closest('.switch-field').querySelector('.field-help').textContent = t('wellbeing.eingeschaltetAusschaltenMachtDen'); toast(t('wellbeing.eingeschaltetRichtenSieJetzt')); } else { toast(t('wellbeing.ausgeschaltet')); await reload(); }
        } catch (error) { input.checked = !on; toast(error.message, 'error'); }
      }),
    data.tracking.enabled ? h('button', { class: 'btn ghost small bf-renew', type: 'button', onClick: async () => {
      try { showSetup(await post('/whatsapp/befinden/standort', { enabled: true })); toast(t('wellbeing.neuerZugangscodeErzeugtDer')); } catch (error) { toast(error.message, 'error'); }
    } }, icon('refresh', 14), t('wellbeing.neueAdressenErzeugen')) : null,
    setup);

  // Daten
  const privacy = h('section', { class: 'panel glass' },
    h('h3', {}, icon('shield', 16), t('wellbeing.ihreDaten')),
    switchField(t('wellbeing.woechentlicheErinnerung'), data.push ? t('wellbeing.sonntagabendEineKurzeMitteilung') : t('wellbeing.sonntagabendEinKurzerHinweis'),
      data.notify, async (on, input) => {
        try { await post('/whatsapp/befinden/einstellungen', { notify: on }); toast(on ? t('wellbeing.erinnerungEingeschaltet') : t('wellbeing.erinnerungAusgeschaltet')); } catch (error) { input.checked = !on; toast(error.message, 'error'); }
      }),
    h('p', { class: 'note' }, icon('info', 14), h('span', {}, fromServer('wellbeing.serverNote', data.note), t('wellbeing.allesLiegtVerschluesseltIn'), data.is_client ? t('wellbeing.undWirdNurUeber') : '.')),
    h('div', { class: 'bf-danger' },
      h('button', { class: 'btn ghost', type: 'button', disabled: !work.count && !work.open, onClick: async () => {
        if (await confirmDialog(t('wellbeing.arbeitszeitenLoeschen'), t('wellbeing.alleErfasstenArbeitszeitenWerden'))) act(() => del('/whatsapp/befinden/arbeit'), t('wellbeing.arbeitszeitenGeloescht'));
      } }, icon('trash', 14), t('wellbeing.arbeitszeitenLoeschen2')),
      h('button', { class: 'btn danger', type: 'button', onClick: async () => {
        if (await confirmDialog(t('wellbeing.zustimmungZurueckziehen'), t('wellbeing.arbeitszeitenSelbsteinschaetzungenUndDer'), t('wellbeing.allesLoeschen'))) act(() => del('/whatsapp/befinden'), t('wellbeing.allesGeloescht'));
      } }, t('wellbeing.zustimmungZurueckziehenUndAlles'))));

  clear(main, h('div', { class: 'page wide wa-page bf-page' }, head,
    data.crisis?.active ? helpPanel(data.help, true) : null,
    h('div', { class: 'wa-top' }, status, checkin),
    hints, reflectPanel, timeline, topics, workPanel, phases, tracking,
    data.crisis?.active ? null : helpPanel(data.help),
    privacy));
  return null;
}
