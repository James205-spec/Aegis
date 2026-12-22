// KI-Ermittler: Suchplan, Teil-Agenten, Suchradius und belegte Funde einer Recherche (Abschnitt „scout“).
// i18n: all texts from the catalog
import { duration, h, icon } from '../ui.js';
import { lazy, locale, t } from '../i18n.js';

if (!document.getElementById('osint-scout-css')) {
  document.head.append(h('link', { id: 'osint-scout-css', rel: 'stylesheet', href: '/static/css/osint-scout.css' }));
}

const REL_CLASS = { sicher: 'ok', wahrscheinlich: 'warn', unklar: '' };
const ORIGIN = lazy(() => ({ ki: t('osintscout.vomHauptmodell'), plan: t('osintscout.festerPlan'), spur: t('osintscout.spurAusRundeDavor') }));
const AGENT_STATE = lazy(() => ({ wartet: t('osintscout.waiting'), 'l\u00e4uft': t('osintscout.laeuft'), fertig: t('osintscout.done'), fehler: t('osintscout.fehler') }));

const deDate = (iso) => (/^\d{4}-\d{2}-\d{2}/.test(iso || '') ? `${iso.slice(8, 10)}.${iso.slice(5, 7)}.${iso.slice(0, 4)}` : (iso || ''));
const km = (value) => `${Number(value).toLocaleString(locale(), { maximumFractionDigits: 1 })} km`;

function cite(n, onCite) {
  return n ? h('button', { type: 'button', class: 'cite', title: t('osintscout.quelle', { n }), onClick: () => onCite(n) }, String(n)) : null;
}

function kpi(label, value) {
  return h('div', { class: 'kpi' }, h('span', { class: 'kpi-label' }, label), h('strong', { class: 'kpi-value' }, String(value ?? 0)));
}

function factItem(f, onCite) {
  return h('li', { class: `scout-fact rel-${f.relation}`, id: `fund-${f.id}` },
    h('div', { class: 'scout-fact-head' },
      h('span', { class: 'tag' }, f.kind_label),
      h('span', { class: `badge ${REL_CLASS[f.relation] || ''}`, title: f.why }, f.relation_label),
      f.by === 'ki' ? h('span', { class: 'badge', title: t('osintscout.vonEinemTeilAgenten') }, icon('spark', 11), t('osintscout.ki')) : null,
      f.pdf ? h('span', { class: 'badge' }, 'PDF') : null,
      h('span', { class: 'grow' }),
      cite(f.source, onCite)),
    f.text ? h('strong', { class: 'scout-fact-text' }, f.text) : null,
    h('q', { class: 'scout-quote' }, f.quote),
    h('small', { class: 'muted block' }, h('a', { href: f.url, target: '_blank', rel: 'noopener noreferrer' }, f.title || f.host), ` · ${f.host}`));
}

function areaBox(area, onCite) {
  if (!area) return null;
  const list = area.authorities || [];
  return h('div', { class: 'scout-area' },
    h('div', { class: 'scout-area-head' }, icon('radar', 16),
      h('strong', {}, t('osintscout.suchradiusUm', { km: km(area.radius_km), v2: area.center_name || area.label })),
      h('span', { class: 'muted small' }, t('osintscout.oeffentlicheMitWebsite', { places: area.places, v2: area.places === 1 ? t('osintscout.ort') : t('osintscout.orte'), authorities_total: area.authorities_total, v4: area.authorities_total === 1 ? t('osintscout.stelle') : t('osintscout.stellen'), listCount: list.length })),
      cite(area.source, onCite)),
    area.place_names?.length ? h('p', { class: 'muted small scout-places' }, t('osintscout.orteImRadius'), area.place_names.slice(0, 14).join(', '), area.places > 14 ? ' …' : '') : null,
    list.length ? h('ul', { class: 'scout-authorities' }, list.slice(0, 18).map((a) => h('li', { class: `${a.checked ? 'checked' : ''} ${a.named ? 'named' : ''}`.trim(), title: a.named ? t('osintscout.dieWebsiteNenntDen') : a.checked ? t('osintscout.durchsuchtNameNichtGefunden') : t('osintscout.nichtDurchsucht') },
      a.named ? icon('star', 13) : a.checked ? icon('check', 13) : icon('landmark', 13),
      h('span', { class: 'scout-auth-name' }, a.name),
      h('small', { class: 'muted' }, `${a.kind_label || a.kind} · ${km(a.km)}`)))) : null);
}

function jobsBox(jobs, onCite) {
  if (!jobs?.items?.length) return null;
  return h('div', { class: 'scout-jobs' },
    h('h4', { class: 'sub-head' }, icon('tasks', 14), t('osintscout.stellenanzeigen', { total: jobs.total }), cite(jobs.source, onCite)),
    h('p', { class: 'muted small' }, t('osintscout.berufe'), jobs.professions.map(([p, n]) => `${p} (${n})`).join(', '), t('osintscout.orte2'), jobs.cities.map(([c, n]) => `${c} (${n})`).join(', '),
      jobs.oldest ? t('osintscout.veroeffentlichtBis', { deDate: deDate(jobs.oldest), deDate2: deDate(jobs.newest) }) : ''),
    h('div', { class: 'table-wrap' }, h('table', { class: 'data compact' },
      h('thead', {}, h('tr', {}, [t('osintscout.stelle'), t('osintscout.ort'), t('osintscout.entfernung'), t('osintscout.veroeffentlicht')].map((item) => h('th', {}, item)))),
      h('tbody', {}, jobs.items.slice(0, 12).map((j) => h('tr', {},
        h('td', {}, j.url ? h('a', { href: j.url, target: '_blank', rel: 'noopener noreferrer' }, j.title) : j.title),
        h('td', {}, [j.postal_code, j.city].filter(Boolean).join(' ')),
        h('td', {}, j.km != null ? km(j.km) : '–'),
        h('td', {}, deDate(j.date) || '–')))))));
}

function scienceBox(science, onCite) {
  if (!science?.found) return null;
  return h('div', { class: 'scout-science' },
    h('h4', { class: 'sub-head' }, icon('book', 14), t('osintscout.wissenschaft', { name: science.name }), h('span', { class: `badge ${science.near ? 'warn' : ''}` }, science.near ? t('osintscout.einrichtungImRadius') : t('osintscout.bezugUnklar')), cite(science.source, onCite)),
    h('p', { class: 'small' }, [science.institution, t('osintscout.werke', { works_count: science.works_count }), science.cited ? t('osintscout.zitiert', { cited: science.cited }) : null, science.topics?.length ? science.topics.join(', ') : null].filter(Boolean).join(' · ')),
    science.works?.length ? h('ul', { class: 'plain small' }, science.works.slice(0, 4).map((w) => h('li', {}, w.url ? h('a', { href: w.url, target: '_blank', rel: 'noopener noreferrer' }, w.title) : w.title, ` (${w.year || 'o. J.'}${w.venue ? `, ${w.venue}` : ''})`))) : null);
}

function agentRow(task) {
  const hits = (task.read || []).filter((r) => r.hit).length;
  return h('li', { class: `scout-agent state-${task.state}` },
    h('span', { class: 'scout-agent-icon' }, icon(task.icon || 'search', 15)),
    h('div', { class: 'grow' },
      h('div', { class: 'row' }, h('strong', {}, task.title), h('span', { class: 'badge' }, t('osintscout.runde', { round: task.round })), h('span', { class: 'muted small' }, ORIGIN[task.origin] || ''),
        task.model ? h('span', { class: 'badge', title: t('osintscout.eigeneKleineSitzungMit') }, icon('spark', 11), t('osintscout.eigeneSitzung')) : null,
        h('span', { class: 'grow' }), h('span', { class: `badge ${task.found ? 'ok' : ''}` }, t('osintscout.funde', { found: task.found }))),
      h('small', { class: 'muted block' }, task.why),
      task.searched?.length || task.sites?.length ? h('div', { class: 'scout-agent-work' },
        (task.searched || []).map((q) => h('span', { class: 'chip' }, icon('search', 11), q)),
        (task.sites || []).map((s) => h('span', { class: 'chip' }, icon('globe', 11), s))) : null,
      h('small', { class: 'muted block' }, t('osintscout.seitenGelesen', { count: (task.read || []).length, v2: hits ? t('osintscout.mitTreffer', { hits }) : '', v3: task.ms ? ` · ${duration(task.ms)}` : '', v4: task.state === 'fehler' ? t('osintscout.fehler2') : '' })),
      task.notes?.length ? h('small', { class: 'muted block' }, task.notes.slice(0, 3).join(' · ')) : null));
}

/** Ergebnis des KI-Ermittlers als Panel. */
export function scoutPanel(section, onCite) {
  if (!section) return null;
  const stats = section.stats || {};
  const facts = section.facts || [];
  const byId = Object.fromEntries(facts.map((f) => [f.id, f]));
  const summary = section.summary || {};
  const order = { sicher: 0, wahrscheinlich: 1, unklar: 2 };
  const sorted = [...facts].sort((a, b) => order[a.relation] - order[b.relation]);
  const dropped = [
    stats.dropped_radius ? t('osintscout.ausserhalbDesSuchradius', { dropped_radius: stats.dropped_radius }) : null,
    stats.dropped_blocked ? t('osintscout.gesperrteSeitenSozialeNetzwerke', { dropped_blocked: stats.dropped_blocked }) : null,
    stats.dropped_unverified ? t('osintscout.kiAngabenOhneWoertlichen', { dropped_unverified: stats.dropped_unverified }) : null,
    stats.dropped_sensitive ? t('osintscout.textstellenMitSensiblenDaten', { dropped_sensitive: stats.dropped_sensitive }) : null,
  ].filter(Boolean);
  return h('section', { class: 'panel glass scout-panel', id: 'ki-ermittler' },
    h('div', { class: 'finance-head' },
      h('div', {}, h('h3', {}, icon('spark', 17), t('osintscout.kiErmittlerSelbststaendigeSuche')),
        h('p', { class: 'muted small' }, section.planned_by === 'ki'
          ? t('osintscout.dasHauptmodellHatDie')
          : t('osintscout.festerSuchplanOhneKI'))),
      h('div', { class: 'scout-badges' },
        h('span', { class: 'badge' }, section.planned_by === 'ki' ? t('osintscout.planKI') : t('osintscout.planFest')),
        section.model ? h('span', { class: 'badge', title: t('osintscout.hauptmodellUndTeilAgenten') }, icon('cpu', 11), section.model) : null)),
    h('div', { class: 'kpis scout-kpis' },
      kpi(t('osintscout.teilAgenten'), stats.agents), kpi(t('osintscout.runden'), stats.rounds), kpi(t('osintscout.suchanfragen'), stats.queries), kpi(t('osintscout.seitenGelesen2'), stats.pages), kpi(t('osintscout.belegteFunde'), stats.facts)),
    summary.text ? h('div', { class: 'scout-summary' },
      h('p', {}, summary.by === 'ki' ? h('span', { class: 'badge' }, icon('spark', 11), t('osintscout.kiZusammenfassung')) : null, ' ', summary.text),
      summary.points?.length ? h('ul', { class: 'plain' }, summary.points.map((p) => h('li', {}, icon('check', 13), ' ', p.text, ' ',
        p.facts.map((id) => byId[id] ? cite(byId[id].source, onCite) : null)))) : null) : null,
    section.plan_note ? h('p', { class: 'muted small' }, icon('info', 13), t('osintscout.strategieDesHauptmodells', { plan_note: section.plan_note })) : null,
    areaBox(section.area, onCite),
    sorted.length ? [h('h4', { class: 'sub-head' }, icon('search', 14), t('osintscout.belegteFunde2', { sortedCount: sorted.length })),
      h('ol', { class: 'scout-facts' }, sorted.slice(0, 30).map((f) => factItem(f, onCite)))] : null,
    jobsBox(section.jobs, onCite),
    scienceBox(section.science, onCite),
    (section.tasks || []).length ? h('details', { class: 'scout-agents-box', open: facts.length < 4 },
      h('summary', {}, icon('users', 14), t('osintscout.teilAgentenGleichzeitig', { tasksCount: section.tasks.length, v2: section.parallel || 1 })),
      h('ol', { class: 'scout-agents' }, section.tasks.map(agentRow))) : null,
    section.search ? h('p', { class: 'note' }, icon('alert', 14), h('span', {}, t('osintscout.websuche', { search: section.search }))) : null,
    dropped.length ? h('p', { class: 'muted small' }, icon('shield', 13), t('osintscout.verworfen', { dropped: dropped.join(', ') })) : null,
    section.notes?.length ? h('p', { class: 'muted small' }, section.notes.join(' · ')) : null);
}

/** Live-Stand während der Recherche: welche Teil-Agenten laufen und was sie gerade tun. */
export function scoutLive(progress) {
  const agents = progress?.agents || [];
  if (!agents.length) return null;
  return h('div', { class: 'scout-live' },
    h('div', { class: 'scout-live-head' }, icon('spark', 15), h('strong', {}, t('osintscout.kiErmittlerTeilAgenten'))),
    h('ul', {}, agents.map((a) => h('li', { class: `state-${a.state}` },
      a.state === 'l\u00e4uft' ? h('span', { class: 'spinner' }) : a.state === 'fertig' ? icon('check', 13) : icon('clock', 13),
      h('span', { class: 'grow' }, h('strong', {}, a.title), a.doing ? h('small', { class: 'muted block' }, a.doing) : null),
      h('span', { class: 'muted small' }, t('osintscout.funde2', { v1: AGENT_STATE[a.state] || a.state, found: a.found }))))));
}

