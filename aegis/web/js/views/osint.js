// OSINT-Recherche: öffentliche Quellen passiv abfragen – mit Zweck, Quellenangaben und Protokoll.
// i18n: all texts from the catalog
import { api, del, get, post } from '../api.js';
import { navigate, state } from '../app.js';
import { siteViewer } from '../scene3d.js';
import { bytes, chartCard, clear, confirmDialog, dateTime, duration, field, h, icon, markdown, modal, promptDialog, relTime, toast, whenDropdownsClosed } from '../ui.js';
import { DEEP_KINDS, deepOption, deepPanel, drawDeepList } from './osint-deep.js';
import { personForm, personProgress, personSnapshot, personView } from './osint-person.js';
import { scoutLive, scoutPanel } from './osint-scout.js';
import { lazy, locale, t } from '../i18n.js';

const KIND_ICON = { domain: 'globe', company: 'building', ip: 'server', personcheck: 'user', person: 'scale', file: 'file' };
const RISK_LABEL = lazy(() => ({ gering: t('osint.geringesRisiko'), mittel: t('osint.mittleresRisiko'), hoch: t('osint.hohesRisiko') }));
// Check kinds come from the server (osint/service.py KINDS) and are translated by key.
const kindName = (kind, label) => t(`osintkind.${kind}`, null, label);
const purposeName = (purpose, label) => t(`osintpurpose.${purpose}`, null, label);
const SEVERITY = lazy(() => ({ hoch: t('osint.hoch'), mittel: t('osint.mittel'), niedrig: t('osint.niedrig'), info: t('osint.hinweis'), ok: t('osint.inOrdnung') }));
const PURPOSE_BY_KIND = {
  domain: ['angriffsflaeche', 'lieferantenpruefung', 'markenschutz', 'reputation', 'sonstiges'],
  company: ['lieferantenpruefung', 'reputation', 'markenschutz', 'sonstiges'],
  ip: ['angriffsflaeche', 'lieferantenpruefung', 'markenschutz', 'sonstiges'],
  personcheck: ['geschaeftspartner', 'lieferantenpruefung', 'sanktionspruefung', 'sonstiges'],
  person: ['sanktionspruefung'],
  file: ['datenleck'],
};
const USE_CASES = lazy(() => [
  { kind: 'domain', icon: 'shield', title: t('osint.eigeneAngriffsflaeche'), text: t('osint.wasSehenAngreiferVon'), purpose: 'angriffsflaeche' },
  { kind: 'company', icon: 'building', title: t('osint.lieferantPruefen'), text: t('osint.handelsregisterBilanzenGesellschafterSanktionslisten'), purpose: 'lieferantenpruefung' },
  { kind: 'personcheck', icon: 'user', title: t('osint.geschaeftspartnerPruefen'), text: t('osint.personMitUngefaehremStandort'), purpose: 'geschaeftspartner' },
  { kind: 'domain', icon: 'radar', title: t('osint.phishingDomainsFinden'), text: t('osint.verwechselbareSchreibweisenIhresNamens'), purpose: 'markenschutz', lookalikes: true },
  { kind: 'file', icon: 'file', title: t('osint.dateiVorDemVersand'), text: t('osint.autorenGPSPositionKommentare'), purpose: 'datenleck' },
]);

// Was jede Recherche-Art prüft – steht als Vorschau unter dem Suchfeld
const CHECKS = lazy(() => ({
  company: [t('osint.handelsregister'), t('osint.gesellschafterUndEigentuemerkette'), t('osint.weitereFirmenDerBeteiligten'), t('osint.sanktionslisten'), t('osint.firmensitzIn3D'), t('osint.websiteUndImpressum'), t('osint.presse')],
  personcheck: [t('osint.funktionenUndBeteiligungen'), t('osint.firmenDerPersonJe'), t('osint.impressenImNetz'), t('osint.sanktionslisten'), t('osint.presseUndLokalzeitungen'), t('osint.belegteVerbindungen')],
  domain: [t('osint.dnsUndEMail'), t('osint.zertifikateUndSubdomains'), t('osint.websiteUndImpressum'), t('osint.bekannteDatenlecks'), t('osint.phishingDomainsAufWunsch')],
  ip: [t('osint.netzbetreiber'), t('osint.autonomesSystem'), t('osint.reverseDNS')],
  person: [t('osint.euUNUndOFAC'), t('osint.nurLokalerAbgleichKein')],
}));
const EXAMPLES = ['Polarstern Logistik GmbH', 'Hanna Wendelmoor', 'nordlicht.example', '203.0.113.10'];
const LEGAL_FORM = /(^|[\s,])(gmbh|mbh|ag|ug|kg|ohg|gbr|se|kgaa|e\.\s?k\.?|e\.\s?v\.?|eg|ltd\.?|inc\.?|llc|s\.a\.|b\.v\.|stiftung|holding|hrb|hra|co\.)([\s,.)]|$)/i;

/** Errät aus der Eingabe, was gemeint ist: IP, Domain/E-Mail, Firma oder Person. Leer, wenn nichts erkennbar ist. */
export function detectKind(text) {
  const item = String(text || '').trim();
  if (item.length < 3) return '';
  if (/^(\d{1,3}\.){3}\d{1,3}$/.test(item) || (/^[0-9a-f:]+$/i.test(item) && (item.match(/:/g) || []).length >= 2)) return 'ip';
  if (/^\S+@\S+\.\S+$/.test(item) || /^(https?:\/\/)?([a-z0-9äöü-]+\.)+[a-z]{2,}(\/\S*)?$/i.test(item)) return 'domain';
  if (LEGAL_FORM.test(item) || /[&\d]/.test(item)) return 'company';
  const words = item.split(/\s+/);
  const nameWord = /^(\p{Lu}[\p{Ll}'’-]+(-\p{Lu}[\p{Ll}]+)?|von|van|de|der|den|zu|zur|Dr\.|Prof\.)$/u;
  if (words.length >= 2 && words.length <= 5 && words.every((w) => nameWord.test(w))) return 'personcheck';
  return 'company';
}

let meta = null;

function riskBadge(risk, score) {
  if (!risk) return h('span', { class: 'badge pending' }, t('osint.laeuft'));
  return h('span', { class: `badge risk-${risk}` }, `${risk[0].toUpperCase()}${risk.slice(1)}`, score !== null && score !== undefined ? h('b', {}, ` ${score}`) : null);
}

function cites(numbers, onCite) {
  return (numbers || []).map((n) => h('button', { type: 'button', class: 'cite', title: t('osint.quelle', { n }), onClick: () => onCite(n) }, String(n)));
}

// --- Übersicht -------------------------------------------------------------------------------
export async function renderOsint(main, parts, query) {
  meta = await get('/osint/meta');
  if (!meta.allowed) {
    clear(main, h('div', { class: 'page' }, h('div', { class: 'empty glass' }, icon('lock', 28), h('h2', {}, t('osint.nichtFreigegeben')),
      h('p', {}, meta.enabled ? t('osint.dieOSINTRechercheIst') : t('osint.dieOSINTRechercheIst2')))));
    return null;
  }
  const [first, second] = parts || [];
  if (first === 'akte' && second) return renderDossier(main, second);
  if (first === 'akten') return renderOverview(main, query, 'akten');
  if (first === 'tief') return renderOverview(main, query, 'tief');
  if (first) return renderCase(main, first);
  return renderOverview(main, query);
}

const CHART_TABS = lazy(() => ({ umsatz: t('osint.umsatz'), ergebnis: t('osint.ergebnis'), mitarbeiter: t('osint.mitarbeiter') }));

/** Veränderung zum Vorjahr als Text mit Pfeil – nie nur über die Farbe. */
function trend(now, before, rated = true) {
  if (now === null || now === undefined || !before) return null;
  const change = Math.round(((now - before) / Math.abs(before)) * 100);
  if (!change) return h('span', { class: 'trend' }, t('osint.0ZumVorjahr'));
  return h('span', { class: `trend${rated ? (change < 0 ? ' down' : ' up') : ''}` }, t('osint.zumVorjahr', { v1: change < 0 ? '▼' : '▲', abs: Math.abs(change).toLocaleString(locale()) }));
}

/** Mehrere Diagramme an einer Stelle: Umschalter oben, darunter das gewählte Diagramm. */
function chartTabs(charts) {
  const holder = h('div', { class: 'finance-chart' }, chartCard(charts[0]));
  const buttons = charts.map((chart, index) => h('button', {
    type: 'button', role: 'tab', class: index ? '' : 'active', 'aria-selected': String(!index),
    onClick: () => {
      buttons.forEach((button, i) => { button.classList.toggle('active', i === index); button.setAttribute('aria-selected', String(i === index)); });
      clear(holder, chartCard(charts[index]));
    },
  }, CHART_TABS[chart.key] || chart.spec?.title || t('osint.diagramm', { v1: index + 1 })));
  const tabs = charts.length > 1 ? h('div', { class: 'segmented', role: 'tablist', 'aria-label': t('osint.kennzahl') }, buttons) : null;
  return { tabs, holder };
}

/** Finanzentwicklung: ein großes Diagramm zum Umschalten, daneben die Kennzahlen des letzten Jahres. */
function financePanel(finance, nd) {
  const { tabs, holder } = chartTabs(finance);
  const rows = nd?.financials || [];
  const cur = nd?.currency || 'EUR';
  const m = (value) => money(value, cur);
  const last = rows[rows.length - 1];
  const prev = rows[rows.length - 2] || {};
  const tile = (label, value, extra, negative = false) => h('div', { class: `kpi${negative ? ' neg' : ''}` },
    h('span', { class: 'kpi-label' }, label), h('strong', { class: 'kpi-value' }, value), extra || null);
  const kpis = last ? h('div', { class: 'kpis' },
    last.revenue !== null ? tile(t('osint.umsatz2', { year: last.year }), m(last.revenue), trend(last.revenue, prev.revenue)) : null,
    last.earnings !== null ? tile(t('osint.jahresergebnis', { year: last.year }), m(last.earnings),
      h('span', { class: 'trend' }, `${last.earnings < 0 ? t('osint.verlust') : t('osint.gewinn')}${prev.earnings !== null && prev.earnings !== undefined ? t('osint.vorjahr', { m: m(prev.earnings) }) : ''}`), last.earnings < 0) : null,
    last.equity !== null ? tile(t('osint.eigenkapital', { year: last.year }), m(last.equity),
      h('span', { class: 'trend' }, last.equity < 0 ? t('osint.bilanziellUeberschuldet') : t('osint.vorjahr2', { m: m(prev.equity ?? null) })), last.equity < 0) : null,
    last.employees !== null ? tile(t('osint.mitarbeiter2', { year: last.year }), last.employees.toLocaleString(locale()), trend(last.employees, prev.employees, false)) : null) : null;
  return h('section', { class: 'panel glass finance' },
    h('div', { class: 'finance-head' },
      h('div', {}, h('h3', {}, icon('chart', 17), t('osint.finanzentwicklung')), h('p', { class: 'muted small' }, t('osint.quelleBundesanzeigerUeberDas'))),
      tabs),
    h('div', { class: kpis ? 'finance-body' : '' }, holder, kpis));
}

const SYMBOLS = { EUR: '€', USD: '$', GBP: '£', JPY: '¥' };
const money = (value, currency = 'EUR') => {
  if (value === null || value === undefined) return '–';
  const size = Math.abs(value);
  const sign = value < 0 ? '−' : '';
  const sym = SYMBOLS[currency] || currency || '€';
  if (size >= 1e9) return t('osint.mrd', { sign, v2: (size / 1e9).toLocaleString(locale(), { maximumFractionDigits: 1 }), sym });
  if (size >= 1e6) return t('osint.mio', { sign, v2: (size / 1e6).toLocaleString(locale(), { maximumFractionDigits: 1 }), sym });
  if (size >= 1e3) return t('osint.tsd', { sign, v2: Math.round(size / 1e3).toLocaleString(locale()), sym });
  return `${sign}${Math.round(size).toLocaleString(locale())}\u00a0${sym}`;
};
const dateDe = (iso) => (iso ? iso.slice(0, 10).split('-').reverse().join('.') : '');

function legalModal() {
  const groups = {};
  meta.sources.forEach((source) => { (groups[source.group] ||= []).push(source); });
  modal({
    title: t('osint.quellenUndRechtlicherRahmen'), wide: true,
    body: h('div', { class: 'form' },
      h('ul', { class: 'principles' },
        h('li', {}, icon('check', 15), h('span', {}, h('strong', {}, t('osint.nurOeffentlicheQuellen')), t('osint.ueberDokumentierteSchnittstellenKeine'))),
        h('li', {}, icon('check', 15), h('span', {}, h('strong', {}, t('osint.passiv')), t('osint.keinePortScansKeine'))),
        h('li', {}, icon('check', 15), h('span', {}, h('strong', {}, t('osint.zweckbindung')), t('osint.jedeRechercheBrauchtEinen'))),
        h('li', {}, icon('check', 15), h('span', {}, h('strong', {}, t('osint.personenNurMitAnlass')), t('osint.diePersonenpruefungBrauchtEinen'))),
        h('li', {}, icon('check', 15), h('span', {}, h('strong', {}, t('osint.firmenEindeutigZuordnen')), t('osint.dasHandelsregisterFragtGis'))),
        h('li', {}, icon('check', 15), h('span', {}, h('strong', {}, t('osint.offeneKartendaten')), t('osint.das3DModellDes'))),
        h('li', {}, icon('check', 15), h('span', {}, h('strong', {}, t('osint.nachrechercheMitMass')), t('osint.fundeVerfolgtGisEine'))),
        h('li', {}, icon('check', 15), h('span', {}, h('strong', {}, t('osint.bilderOhneGesichtserkennung')), t('osint.dieFotosDerFirmen'))),
        h('li', {}, icon('check', 15), h('span', {}, h('strong', {}, t('osint.kiNurMitBeleg')), t('osint.dieKIAnalyseBekommt'))),
        h('li', {}, icon('check', 15), h('span', {}, h('strong', {}, t('osint.speicherbegrenzung')), t('osint.ergebnisseLiegenAES256', { retention_days: meta.retention_days, dossier_retention_days: meta.dossier_retention_days })))),
      Object.entries(groups).map(([group, sources]) => [h('h3', { class: 'small-head' }, group), h('div', { class: 'table-wrap' }, h('table', { class: 'data compact' },
        h('thead', {}, h('tr', {}, h('th', {}, t('osint.quelle2')), h('th', {}, t('osint.liefert')), h('th', {}, t('osint.verlaesstDasHaus')), h('th', {}, ''))),
        h('tbody', {}, sources.map((source) => h('tr', { class: source.enabled ? '' : 'inactive' },
          h('td', {}, h('strong', {}, source.name), h('div', { class: 'muted small' }, source.provider)),
          h('td', { class: 'small' }, source.purpose), h('td', { class: 'small' }, source.sends),
          h('td', {}, source.enabled ? h('a', { href: source.url, target: '_blank', rel: 'noopener noreferrer', title: source.basis }, icon('external', 14))
            : h('span', { class: 'badge' }, source.needs_key && !source.key_set ? t('osint.schluesselFehlt') : 'aus')))))))]),
      h('p', { class: 'note' }, icon('info', 14), meta.legal_note)),
    actions: [{ label: t('common.close') }],
  });
}

async function renderOverview(main, query, initialTab = 'faelle') {
  const page = h('div', { class: 'page wide osint' });
  clear(main, page);
  // Ohne Vorgabe errät Ægis die Art aus der Eingabe; ein Klick auf einen Reiter legt sie fest.
  let kind = query?.get('art') && PURPOSE_BY_KIND[query.get('art')] ? query.get('art') : '';
  let auto = !kind;
  let tab = initialTab;
  let preset = {};
  if (query?.get('name')) preset.target = query.get('name');
  if (query?.get('firma')) preset.company = query.get('firma');
  if (query?.get('register')) preset.register_id = query.get('register');
  if (query?.get('zweck')) preset.purpose = query.get('zweck');
  const isAdmin = state.user.role === 'admin';

  const target = h('input', { type: 'text', autocomplete: 'off', spellcheck: 'false' });
  const targetLabel = h('span', { class: 'field-label' });
  const targetHelp = h('span', { class: 'field-help' });
  const detectBox = h('div', { class: 'detect-line', 'aria-live': 'polite' });
  const purpose = h('select', { 'aria-label': t('osint.zweck') });
  const note = h('input', { type: 'text', placeholder: t('osint.wofuerWirdDieRecherche'), maxlength: 300 });
  const noteField = field(t('osint.begruendung'), note, t('osint.pflichtBeiSonstigerZweck'));
  const lookalikes = h('input', { type: 'checkbox' });
  const extra = { domain: h('input', { type: 'text', placeholder: t('osint.domainPlaceholder') }), vat: h('input', { type: 'text', placeholder: 'DE123456789' }),
    country: h('input', { type: 'text', placeholder: 'DE', maxlength: 2 }), birth: h('input', { type: 'text', placeholder: 'z. B. 1961', maxlength: 4, inputmode: 'numeric' }),
    subject: h('select', {}, h('option', { value: '' }, t('osint.personOderOrganisation')), h('option', { value: 'person' }, t('osint.person')), h('option', { value: 'organisation' }, t('osint.organisation'))) };
  const fileInput = h('input', { type: 'file', hidden: true, accept: FILE_ACCEPT });
  const formBody = h('div', { class: 'form' });
  // Firma vorab im Handelsregister festlegen: Registergericht und -nummer statt nur des Namens
  let chosen = null;
  const pickBox = h('div', { class: 'company-pick' });
  const lookup = h('button', { class: 'btn', type: 'button', title: t('osint.suchtPassendeFirmenIm') }, icon('search', 15), t('osint.imRegisterSuchen'));
  function drawPick(candidates = null, message = '') {
    if (chosen) {
      clear(pickBox, h('div', { class: 'picked glass' }, icon('check', 15),
        h('span', {}, h('strong', {}, chosen.name), h('small', { class: 'muted block' }, t('osint.amtsgericht', { register: chosen.register, court: chosen.court, v3: chosen.address ? ` · ${chosen.address}` : '' }))),
        h('button', { class: 'icon-btn', type: 'button', title: t('osint.auswahlAufheben'), onClick: () => { chosen = null; drawPick(); } }, icon('x', 14))));
      return;
    }
    if (message) { clear(pickBox, h('p', { class: 'muted small' }, message)); return; }
    if (!candidates) { clear(pickBox); return; }
    clear(pickBox, h('p', { class: 'muted small' }, t('osint.imHandelsregisterBitteDie', { candidatesCount: candidates.length, v2: candidates.length === 1 ? t('osint.firma') : t('osint.firmen') })),
      h('ul', { class: 'candidates' }, candidates.map((c) => h('li', {}, h('button', { type: 'button', class: 'candidate glass',
        onClick: () => { chosen = c; target.value = c.name; drawPick(); } },
        h('span', {}, h('strong', {}, c.name), h('small', { class: 'muted block' }, [c.address || c.city, c.purpose].filter(Boolean).join(' · '))),
        h('span', { class: 'cand-reg' }, h('span', { class: 'tag' }, c.register), h('small', { class: 'muted block' }, c.court)),
        c.active ? null : h('span', { class: 'badge failed' }, t('osint.geloescht')))))));
  }
  lookup.addEventListener('click', async () => {
    chosen = null;
    lookup.disabled = true;
    try {
      const found = await get(`/osint/companies?q=${encodeURIComponent(target.value)}`);
      drawPick(found.length ? found : null, found.length ? '' : t('osint.keinPassenderEintragIm'));
    } catch (error) { toast(error.message, 'error'); }
    lookup.disabled = false;
  });
  let detectTimer = 0;
  target.addEventListener('input', () => {
    if (chosen && target.value !== chosen.name) { chosen = null; drawPick(); }
    if (!target.value.trim()) auto = true;
    if (!auto) return;
    clearTimeout(detectTimer);
    detectTimer = setTimeout(() => {
      const found = detectKind(target.value);
      if (found === kind) return;
      kind = found; preset = {}; chosen = null;
      drawKinds(); drawForm(false);
    }, 320);
  });
  const searchField = h('div', { class: 'search-field' },
    h('label', { class: 'field' }, targetLabel, h('div', { class: 'input-row big' }, h('span', { class: 'search-icon' }, icon('search', 18)), target, lookup), targetHelp),
    pickBox, detectBox);
  const submit = h('button', { class: 'btn primary', type: 'submit' }, icon('radar', 16), t('osint.rechercheStarten'));
  const deepCtl = deepOption(meta);
  const deepBox = h('div', { class: 'deep-box' }, deepCtl.el);
  const listBox = h('div');
  let personCtl = null;

  function setKind(next, manual = true) {
    kind = next; auto = !manual; preset = {}; chosen = null;
    drawKinds(); drawForm();
  }

  /** Zeile unter dem Suchfeld: was erkannt wurde, was geprüft wird – und der schnelle Wechsel, falls falsch geraten. */
  function drawDetect() {
    if (!kind) {
      clear(detectBox, h('span', { class: 'muted small' }, t('osint.zumBeispiel')),
        EXAMPLES.map((text) => h('button', { type: 'button', class: 'chip-btn', onClick: () => { target.value = text; auto = true; kind = detectKind(text); drawKinds(); drawForm(); } }, text)));
      return;
    }
    if (kind === 'file') { clear(detectBox); return; }
    const other = kind === 'personcheck' ? 'company' : kind === 'company' ? 'personcheck' : '';
    clear(detectBox,
      h('span', { class: 'detect-kind' }, icon(KIND_ICON[kind], 14), auto ? t('osint.erkannt', { v1: kindName(kind, meta.kinds[kind]) }) : kindName(kind, meta.kinds[kind])),
      h('span', { class: 'detect-checks' }, (CHECKS[kind] || []).map((text) => h('span', { class: 'tag' }, text))),
      auto && other ? h('button', { type: 'button', class: 'link', onClick: () => { const value = target.value; setKind(other); target.value = value; } },
        other === 'company' ? t('osint.gemeintIstEineFirma') : t('osint.gemeintIstEinePerson')) : null);
  }

  function syncPurpose() {
    const options = PURPOSE_BY_KIND[kind];
    clear(purpose, options.map((id) => h('option', { value: id, selected: id === (preset.purpose || options[0]) }, purposeName(id, meta.purposes[id]))));
    purpose.disabled = options.length === 1;
    noteField.hidden = purpose.value !== 'sonstiges';
  }
  purpose.addEventListener('change', () => { noteField.hidden = purpose.value !== 'sonstiges'; });

  function drawForm(focus = true) {
    drawDetect();
    deepBox.hidden = !DEEP_KINDS.includes(kind);
    searchField.hidden = kind === 'file';
    lookup.hidden = !(kind === 'company' && meta.register);
    targetHelp.textContent = '';
    if (!kind) {
      targetLabel.textContent = t('osint.wasMoechtenSiePruefen');
      target.placeholder = t('osint.firmaPersonDomainE');
      if (preset.target !== undefined) target.value = preset.target;
      drawPick();
      clear(formBody);
      submit.hidden = false;
      if (focus) target.focus();
      return;
    }
    syncPurpose();
    const labels = { domain: [t('osint.domainWebsiteOderE'), t('osint.zBNordlichtExample')], company: [t('osint.firmenname'), t('osint.zBPolarsternLogistik')],
      ip: [t('osint.oeffentlicheIPAdresse'), 'z. B. 203.0.113.10'], person: [t('osint.nameDerPersonOder'), t('osint.vorUndNachnameOder')] };
    if (kind === 'file') {
      clear(formBody,
        h('div', {
          class: 'dropzone glass', tabindex: 0, role: 'button',
          onClick: () => fileInput.click(), onKeydown: (event) => { if (event.key === 'Enter') fileInput.click(); },
          onDragover: (event) => { event.preventDefault(); event.currentTarget.classList.add('over'); },
          onDragleave: (event) => event.currentTarget.classList.remove('over'),
          onDrop: (event) => { event.preventDefault(); event.currentTarget.classList.remove('over'); if (event.dataTransfer.files[0]) inspectFile(event.dataTransfer.files[0]); },
        }, icon('upload', 26), h('strong', {}, t('osint.eigeneDateiHierherZiehen')),
        h('span', { class: 'muted' }, t('osint.fotosAuchHEICVom'))),
        h('p', { class: 'note' }, icon('info', 14), t('osint.zweckDatenleckPruefungEigener')));
      submit.hidden = true;
      return;
    }
    submit.hidden = false;
    if (kind === 'personcheck') {
      if (preset.target !== undefined) target.value = preset.target;
      targetLabel.textContent = t('osint.nameDerPerson');
      target.placeholder = t('osint.vorUndNachnameZ');
      drawPick();
      personCtl = personForm(meta, { purpose, target, company: preset.company || '' });
      clear(formBody, personCtl.body);
      if (focus) target.focus();
      return;
    }
    const [label, placeholder] = labels[kind];
    targetLabel.textContent = label;
    target.placeholder = placeholder;
    if (preset.target !== undefined) target.value = preset.target;
    lookalikes.checked = Boolean(preset.lookalikes);
    drawPick();
    if (kind === 'company' && meta.register) targetHelp.textContent = t('osint.amGenauestenMitRechtsform');
    clear(formBody,
      kind === 'domain' ? h('label', { class: 'check-row' }, lookalikes, h('span', {}, h('strong', {}, t('osint.verwechselbareDomainsSuchen')), h('small', {}, t('osint.prueftRund90Schreibvarianten')))) : null,
      kind === 'company' ? [field(t('osint.websiteOptional'), extra.domain, t('osint.wennBekanntGisLiest')),
        h('details', { class: 'more-fields' }, h('summary', {}, t('osint.weitereAngabenOptionalUSt')),
          h('div', { class: 'form-row' }, field(t('osint.ustIdNrOptional'), extra.vat), field(t('osint.landOptional'), extra.country)))] : null,
      kind === 'person' ? [h('div', { class: 'form-row three' }, field(t('osint.art'), extra.subject), field(t('osint.geburtsjahrOptional'), extra.birth), field(t('osint.landOptional'), extra.country)),
        h('p', { class: 'note' }, icon('lock', 14), t('osint.namenVonPersonenWerden'))] : null,
      h('div', { class: 'form-row' }, field(t('osint.zweck'), purpose, t('osint.ohneZweckKeineRecherche')), noteField));
    if (focus) target.focus();
  }

  async function inspectFile(file) {
    const form = new FormData();
    form.append('file', file);
    const busy = toast(t('osint.wirdGeprueft', { name: file.name }));
    try {
      const result = await api('/osint/file', { method: 'POST', form });
      window.__aegisLastFile = file;
      navigate(`#/recherche/${result.id}`);
    } catch (error) { toast(error.message, 'error'); }
    return busy;
  }
  fileInput.addEventListener('change', () => { if (fileInput.files[0]) inspectFile(fileInput.files[0]); fileInput.value = ''; });

  async function start(event) {
    event.preventDefault();
    if (!kind) kind = detectKind(target.value);
    if (!kind) { toast(t('osint.bitteEingebenWasGeprueft'), 'error'); target.focus(); return; }
    if (!formBody.childElementCount) { drawKinds(); drawForm(); return; }
    const options = {};
    if (kind === 'domain') options.lookalikes = lookalikes.checked;
    if (kind === 'company') Object.assign(options, { domain: extra.domain.value, vat_id: extra.vat.value, country: extra.country.value }, chosen ? { register_id: chosen.id } : preset.register_id ? { register_id: preset.register_id } : {});
    if (kind === 'person') Object.assign(options, { subject: extra.subject.value, birth_year: extra.birth.value, country: extra.country.value });
    let body = { kind, target: target.value, purpose: purpose.value, note: note.value, options };
    if (kind === 'personcheck') {
      try { body = personCtl.collect(); } catch (error) { toast(error.message, 'error'); return; }
    }
    if (DEEP_KINDS.includes(kind)) body = { ...body, options: { ...(body.options || {}), ...deepCtl.value() } };
    submit.disabled = true;
    try {
      const created = await post('/osint/cases', body);
      navigate(`#/recherche/${created.id}`);
    } catch (error) { toast(error.message, 'error'); submit.disabled = false; }
  }

  const kinds = h('div', { class: 'segmented kinds', role: 'tablist' });
  function drawKinds() {
    clear(kinds, Object.entries(meta.kinds).map(([id, label]) => h('button', {
      type: 'button', role: 'tab', class: id === kind ? 'active' : '', 'aria-selected': id === kind ? 'true' : 'false',
      onClick: () => { const keep = auto ? target.value : ''; setKind(id); target.value = id === 'file' ? '' : keep; },
    }, icon(KIND_ICON[id], 15), kindName(id, label))));
  }

  async function drawList() {
    if (tab === 'akten') {
      await drawDossierList(listBox);
      return;
    }
    if (tab === 'tief') {
      await drawDeepList(listBox);
      return;
    }
    if (tab === 'protokoll') {
      const rows = await get('/osint/log');
      clear(listBox, h('section', { class: 'panel glass' },
        h('p', { class: 'muted small' }, t('osint.jedeAusgehendeAnfrageDer', { retention_days: meta.retention_days })),
        rows.length ? h('div', { class: 'table-wrap' }, h('table', { class: 'data compact log' },
          h('thead', {}, h('tr', {}, h('th', {}, t('osint.zeit')), h('th', {}, t('osint.person')), h('th', {}, t('osint.quelle2')), h('th', {}, t('osint.anfrage')), h('th', {}, t('osint.rechercheZweck')), h('th', { class: 'n' }, t('osint.status')), h('th', { class: 'n' }, t('osint.dauer')))),
          h('tbody', {}, rows.map((row) => h('tr', {},
            h('td', { class: 'nowrap' }, dateTime(row.ts)), h('td', {}, row.user_name || '–'),
            h('td', {}, h('span', { class: 'tag' }, row.source)),
            h('td', { class: 'url-cell', title: row.url }, row.url),
            h('td', { class: 'small' }, row.target ? `${row.target} · ${purposeName(row.purpose, meta.purposes[row.purpose] || '')}` : t('osint.sanktionslistenLaden')),
            h('td', { class: 'n' }, row.cached ? h('span', { class: 'badge' }, t('osint.cache')) : row.status ? h('span', { class: `badge ${row.status < 400 ? 'ok' : 'failed'}` }, row.status) : h('span', { class: 'badge failed', title: row.error }, t('osint.fehler'))),
            h('td', { class: 'n' }, row.cached ? '–' : duration(row.ms))))))) : h('p', { class: 'muted' }, t('osint.nochKeineAnfragen'))));
      return;
    }
    const cases = await get('/osint/cases');
    if (!cases.length) {
      clear(listBox, h('h2', { class: 'section-title' }, t('osint.wofuerGisRecherchiert')),
        h('div', { class: 'card-grid' }, USE_CASES.map((use) => h('button', {
          class: 'card glass', type: 'button',
          onClick: () => { kind = use.kind; auto = false; preset = { purpose: use.purpose, lookalikes: use.lookalikes }; drawKinds(); drawForm(); page.scrollTo?.(0, 0); },
        }, h('div', { class: 'kb-icon' }, icon(use.icon, 20)), h('h3', {}, use.title), h('p', { class: 'muted' }, use.text)))));
      return;
    }
    clear(listBox, h('section', { class: 'panel glass' }, h('div', { class: 'table-wrap' }, h('table', { class: 'data cases' },
      h('thead', {}, h('tr', {}, h('th', {}, t('osint.ziel')), h('th', {}, t('osint.zweck')), h('th', {}, t('osint.ergebnis')), isAdmin ? h('th', {}, t('osint.person')) : null, h('th', {}, t('osint.erstellt')), h('th', {}))),
      h('tbody', {}, cases.map((item) => h('tr', { class: 'clickable', onClick: (event) => { if (!event.target.closest('button')) navigate(`#/recherche/${item.id}`); } },
        h('td', {}, h('a', { class: 'doc-link', href: `#/recherche/${item.id}` }, h('span', { class: 'kind-dot' }, icon(KIND_ICON[item.kind], 15)),
          h('span', {}, h('strong', {}, item.target), h('small', { class: 'muted block' }, kindName(item.kind, item.kind_label),
            item.options?.parent_target ? [' · ', h('span', { class: 'follow' }, icon('network', 11), t('osint.folgepruefungZu', { parent_target: item.options.parent_target }))] : null)))),
        h('td', { class: 'small' }, purposeName(item.purpose, item.purpose_label)),
        h('td', {}, item.status === 'laeuft' ? h('span', { class: 'badge pending' }, h('span', { class: 'spinner' }), t('osint.laeuft')) : item.status === 'fehler' ? h('span', { class: 'badge failed' }, t('osint.fehler')) : riskBadge(item.risk, item.score),
          h('small', { class: 'muted block' }, (item.summary || '').replace(/^Risiko \w+ \(\d+\/100\) – /, ''))),
        isAdmin ? h('td', { class: 'small' }, item.user_name) : null,
        h('td', { class: 'small nowrap' }, relTime(item.created_at), item.channel !== 'web' ? h('small', { class: 'muted block' }, item.channel === 'telegram' ? t('osint.ueberTelegram') : t('osint.imChat')) : null),
        h('td', { class: 'actions' }, h('button', {
          class: 'icon-btn', type: 'button', title: t('osint.rechercheLoeschen'),
          onClick: async () => {
            if (!await confirmDialog(t('osint.rechercheLoeschen2'), t('osint.dieErgebnisseZuWerden', { target: item.target }))) return;
            await del(`/osint/cases/${item.id}`); toast(t('osint.rechercheGeloescht')); drawList();
          },
        }, icon('trash', 15))))))))));
  }

  const sanctionsLoaded = meta.sanctions.some((list) => list.entries > 0);
  clear(page,
    h('header', { class: 'page-head' },
      h('div', {}, h('h1', {}, t('osint.osintRecherche')),
        h('p', { class: 'muted' }, t('osint.erkenntnisseAusOeffentlichZugaenglichen'))),
      h('button', { class: 'btn', type: 'button', onClick: legalModal }, icon('shield', 16), t('osint.quellenUndRechtsrahmen'))),
    !sanctionsLoaded ? h('div', { class: 'callout glass' }, icon('alert', 18),
      h('span', {}, h('strong', {}, t('osint.sanktionslistenNochNichtGeladen')), isAdmin ? t('osint.ohneDieAmtlichenListen') : t('osint.bitteEinenAdministratorSie')),
      isAdmin ? h('button', {
        class: 'btn', type: 'button',
        onClick: async (event) => {
          const button = event.currentTarget;
          clear(button, h('span', { class: 'spinner' }), t('osint.wirdGeladen')); button.disabled = true;
          try {
            const res = await post('/osint/sanctions/refresh?wait=1');
            const ok = res.results.filter((r) => r.ok);
            toast(ok.length ? t('osint.listenGeladenEintraege', { okCount: ok.length, reduce: ok.reduce((sum, r) => sum + r.entries, 0) }) : res.results[0]?.message || t('osint.ladenFehlgeschlagen'), ok.length ? 'info' : 'error');
            renderOverview(main, query);
          } catch (error) { toast(error.message, 'error'); button.disabled = false; }
        },
      }, icon('download', 15), t('osint.jetztLaden')) : null) : null,
    h('form', { class: 'panel glass new-case', onSubmit: start },
      h('div', { class: 'new-case-head' }, h('h2', {}, t('osint.neueRecherche')), kinds),
      searchField,
      formBody,
      deepBox,
      h('div', { class: 'row' }, submit, fileInput, h('span', { class: 'muted small grow' }, t('osint.zweckUndAnfragenWerden', { retention_days: meta.retention_days })))),
    h('div', { class: 'segmented list-tabs', role: 'tablist' }, [['faelle', isAdmin ? t('osint.recherchen') : t('osint.ihreRecherchen'), 'list'], ['akten', t('osint.rechercheAkten'), 'folder'], ['tief', t('osint.tiefenrecherchen'), 'spark'],
      ...(isAdmin ? [['protokoll', t('osint.anfrageprotokoll'), 'clock']] : [])].map(([id, label, ic]) => h('button', {
      type: 'button', role: 'tab', class: id === tab ? 'active' : '', 'aria-selected': id === tab ? 'true' : 'false',
      onClick: (event) => {
        tab = id;
        event.currentTarget.parentElement.querySelectorAll('button').forEach((b) => { b.classList.toggle('active', b === event.currentTarget); b.setAttribute('aria-selected', b === event.currentTarget ? 'true' : 'false'); });
        history.replaceState(null, '', id === 'akten' ? '#/recherche/akten' : id === 'tief' ? '#/recherche/tief' : '#/recherche');
        drawList();
      },
    }, icon(ic, 14), label))),
    listBox);
  drawKinds();
  drawForm();
  await drawList();
  return null;
}

// --- Einzelne Recherche ---------------------------------------------------------------------
function scoreRing(score, risk) {
  const radius = 44;
  const length = 2 * Math.PI * radius;
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', '0 0 110 110');
  svg.setAttribute('class', `score-ring risk-${risk}`);
  svg.innerHTML = `<circle class="track" cx="55" cy="55" r="${radius}"/><circle class="value" cx="55" cy="55" r="${radius}" stroke-dasharray="${(score / 100) * length} ${length}" transform="rotate(-90 55 55)"/>`
    + `<text x="55" y="53" text-anchor="middle" class="score-num">${score}</text><text x="55" y="72" text-anchor="middle" class="score-of">${t('osint.of100')}</text>`;
  return svg;
}

const NODE_COLOR = { domain: 'accent', subdomain: 'series-1', ip: 'series-3', mail: 'series-4', ns: 'series-7', registrar: 'series-5', ca: 'series-6',
  network: 'series-3', company: 'series-1', sanction: 'danger', lookalike: 'warn', person: 'series-5', file: 'accent' };

export function graphSvg(graph) {
  const nodes = graph.nodes || [];
  if (nodes.length < 2) return null;
  const W = 680; const H = 440; const cx = W / 2; const cy = H / 2;
  const root = graph.root && nodes.find((n) => n.id === graph.root) ? graph.root : nodes[0].id;
  const adjacency = {};
  (graph.edges || []).forEach((e) => { (adjacency[e.from] ||= []).push(e.to); (adjacency[e.to] ||= []).push(e.from); });
  const level1 = [...new Set(adjacency[root] || [])].slice(0, 16);
  const placed = { [root]: { x: cx, y: cy } };
  level1.forEach((id, i) => {
    const angle = (i / level1.length) * Math.PI * 2 - Math.PI / 2;
    placed[id] = { x: cx + Math.cos(angle) * 150, y: cy + Math.sin(angle) * 132, angle };
  });
  const level2 = [];
  level1.forEach((id) => (adjacency[id] || []).forEach((other) => { if (!placed[other] && !level2.some((l) => l.id === other)) level2.push({ id: other, parent: id }); }));
  level2.slice(0, 14).forEach((item, i, all) => {
    const parent = placed[item.parent];
    const siblings = all.filter((x) => x.parent === item.parent);
    const k = siblings.indexOf(item) - (siblings.length - 1) / 2;
    const angle = parent.angle + k * 0.34;
    placed[item.id] = { x: cx + Math.cos(angle) * 250, y: cy + Math.sin(angle) * 196, angle };
    void i;
  });
  const byId = Object.fromEntries(nodes.map((n) => [n.id, n]));
  const esc = (text) => String(text).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const lines = (graph.edges || []).filter((e) => placed[e.from] && placed[e.to]).map((e) => {
    const a = placed[e.from]; const b = placed[e.to];
    return `<line class="edge${byId[e.from]?.kind === 'sanction' || byId[e.to]?.kind === 'sanction' ? ' alert' : ''}" x1="${a.x}" y1="${a.y}" x2="${b.x}" y2="${b.y}"><title>${esc(e.label)}</title></line>`;
  }).join('');
  const circles = Object.entries(placed).map(([id, p]) => {
    const node = byId[id];
    if (!node) return '';
    const isRoot = id === root;
    const label = node.label.length > 26 ? `${node.label.slice(0, 25)}…` : node.label;
    const anchor = isRoot ? 'middle' : p.x < cx - 20 ? 'end' : p.x > cx + 20 ? 'start' : 'middle';
    const dx = isRoot ? 0 : anchor === 'end' ? -12 : anchor === 'start' ? 12 : 0;
    const dy = isRoot ? 32 : anchor === 'middle' ? (p.y < cy ? -14 : 22) : 4;
    return `<g class="node kind-${node.kind}" style="--node: var(--${NODE_COLOR[node.kind] || 'accent'})"><title>${esc(node.label)}${node.detail ? ` – ${esc(node.detail)}` : ''}</title>`
      + `<circle cx="${p.x}" cy="${p.y}" r="${isRoot ? 17 : 8}"/><text x="${p.x + dx}" y="${p.y + dy}" text-anchor="${anchor}" class="${isRoot ? 'root-label' : ''}">${esc(label)}</text></g>`;
  }).join('');
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  // Beschriftungen außen links und rechts nicht abschneiden: Ansicht so weit wie nötig verbreitern
  let left = 0; let right = W;
  Object.entries(placed).forEach(([id, p]) => {
    const text = (byId[id]?.label || '').slice(0, 26).length * 6.4 + 14;
    if (id !== root && p.x < cx - 20) left = Math.min(left, p.x - text);
    if (id !== root && p.x > cx + 20) right = Math.max(right, p.x + text);
  });
  svg.setAttribute('viewBox', `${Math.floor(left)} 0 ${Math.ceil(right - left)} ${H}`);
  svg.setAttribute('class', 'graph');
  svg.setAttribute('role', 'img');
  svg.setAttribute('aria-label', t('osint.beziehungenZwischenDenGefundenen'));
  svg.innerHTML = lines + circles;
  const kinds = [...new Set(Object.keys(placed).map((id) => byId[id]?.kind).filter(Boolean))];
  const labels = { domain: t('osint.domain'), subdomain: t('osint.subdomain'), ip: t('osint.ipAdresse'), mail: t('osint.mailserver'), ns: t('osint.nameserver'), registrar: t('osint.registrar'), ca: t('osint.zertifizierungsstelle'),
    network: t('osint.netzbetreiber'), company: t('osint.unternehmen'), sanction: t('osint.sanktionsliste'), lookalike: t('osint.verwechselbar'), person: t('osint.person'), file: t('osint.datei') };
  return h('div', { class: 'graph-wrap' }, svg, h('div', { class: 'legend' }, kinds.map((k) => h('span', { style: { '--node': `var(--${NODE_COLOR[k] || 'accent'})` } }, h('i'), labels[k] || k))));
}

function sectionPanels(result, onCite) {
  const s = result.sections || {};
  const panels = [];
  const table = (head, rows, cls = '') => h('div', { class: 'table-wrap' }, h('table', { class: `data compact ${cls}` },
    h('thead', {}, h('tr', {}, head.map((title) => h('th', {}, title)))), h('tbody', {}, rows)));
  const panel = (title, ic, ...content) => h('section', { class: 'panel glass' }, h('h3', {}, icon(ic, 17), title), ...content);

  if (s.sanctions?.hits?.length) {
    panels.push(panel(t('osint.sanktionslistenMoeglicheTreffer'), 'scale',
      h('p', { class: 'note warn' }, icon('alert', 14), t('osint.trefferSindHinweiseAuf')),
      table([t('osint.geprueft'), t('osint.listeneintrag'), t('osint.liste'), t('osint.aehnlichkeit'), t('osint.programm')], s.sanctions.hits.map((hit) => h('tr', {},
        h('td', {}, h('strong', {}, hit.query), h('small', { class: 'muted block' }, hit.role)),
        h('td', {}, hit.name, h('small', { class: 'muted block' }, [hit.kind_label, hit.countries, hit.birth && `geb. ${hit.birth}`].filter(Boolean).join(' · '))),
        h('td', {}, h('a', { href: hit.url, target: '_blank', rel: 'noopener noreferrer' }, `${hit.list_label} ${hit.ref}`), hit.listed_on ? h('small', { class: 'muted block' }, `gelistet ${hit.listed_on}`) : null),
        h('td', {}, h('span', { class: `badge ${hit.strength === 'stark' ? 'failed' : 'pending'}` }, `${Math.round(hit.score * 100)} % · ${hit.strength}`), hit.notes.length ? h('small', { class: 'muted block' }, hit.notes.join(', ')) : null),
        h('td', { class: 'small' }, hit.programme || '–'))))));
  } else if (s.sanctions?.lists?.length) {
    panels.push(panel(t('osint.sanktionslisten'), 'scale', h('p', { class: 'ok-line' }, icon('check', 15), t('osint.keinTrefferFuer', { checked: s.sanctions.checked.join(', ') })),
      h('div', { class: 'tag-cloud' }, s.sanctions.lists.map((list) => h('span', { class: 'tag' }, t('osint.eintraegeStand', { name: list.name, entries: list.entries.toLocaleString(locale()), fetched_at: dateTime(list.fetched_at) }))))));
  }
  if (s.company) {
    const c = s.company;
    const rel = s.relations || {};
    panels.push(panel(t('osint.registerUndKonzern'), 'building', h('dl', { class: 'facts wide' },
      h('dt', {}, t('osint.rechtstraeger')), h('dd', {}, c.name), h('dt', {}, 'LEI'), h('dd', {}, h('a', { href: `https://search.gleif.org/#/record/${c.lei}`, target: '_blank', rel: 'noopener noreferrer' }, c.lei), ` · ${c.lei_status_label}`),
      h('dt', {}, t('osint.sitz')), h('dd', {}, c.address), c.register_number ? [h('dt', {}, t('osint.register')), h('dd', {}, t('osint.registerbehoerde', { register_number: c.register_number, register_id: c.register_id }))] : null,
      h('dt', {}, t('osint.rechtsform')), h('dd', {}, t('osint.elfCode', { legal_form: c.legal_form })), h('dt', {}, t('osint.status')), h('dd', {}, c.status === 'ACTIVE' ? t('osint.active') : c.status),
      rel.parent ? [h('dt', {}, t('osint.muttergesellschaft')), h('dd', {}, `${rel.parent.name} (${rel.parent.country})`)] : null,
      rel.ultimate_parent ? [h('dt', {}, t('osint.konzernspitze')), h('dd', {}, `${rel.ultimate_parent.name} (${rel.ultimate_parent.country})`)] : null,
      rel.children?.length ? [h('dt', {}, t('osint.toechter')), h('dd', {}, `${rel.children_total}: ${rel.children.map((x) => x.name).join(', ')}`)] : null),
      s.alternatives?.length ? h('details', {}, h('summary', {}, t('osint.weitereTrefferImLEI', { alternativesCount: s.alternatives.length })), h('ul', { class: 'plain' }, s.alternatives.map((alt) => h('li', {}, `${alt.name} – ${alt.address} (${alt.lei})`)))) : null));
  }
  if (s.register?.found) {
    const r = s.register;
    const cur = r.currency || 'EUR';
    const people = [...(r.management || []), ...(r.former_management || []).slice(0, 8)];
    const late = (row) => row.delay_months !== null && row.delay_months > 13;
    panels.push(panel(t('osint.handelsregister'), 'building',
      h('dl', { class: 'facts wide' },
        h('dt', {}, t('osint.firma')), h('dd', {}, r.name),
        h('dt', {}, t('osint.register')), h('dd', {}, r.register, ' ', h('span', { class: `badge ${r.status === 'active' ? 'ok' : 'failed'}` }, r.status_label || r.status)),
        h('dt', {}, t('osint.sitz')), h('dd', {}, r.address || '–'),
        r.incorporated ? [h('dt', {}, t('osint.eingetragenSeit')), h('dd', {}, dateDe(r.incorporated))] : null,
        r.capital !== null ? [h('dt', {}, t('osint.kapital')), h('dd', {}, money(r.capital, cur))] : null,
        r.industry ? [h('dt', {}, t('osint.brancheWZ')), h('dd', {}, r.industry)] : null,
        r.lei ? [h('dt', {}, 'LEI'), h('dd', {}, r.lei)] : null,
        r.vat_id ? [h('dt', {}, t('osint.ustIdNr')), h('dd', {}, r.vat_id)] : null,
        r.website ? [h('dt', {}, t('osint.website')), h('dd', {}, r.website)] : null),
      r.purpose ? h('p', { class: 'small muted' }, r.purpose) : null,
      people.length ? [h('h4', { class: 'sub-head' }, t('osint.vertretung')), table([t('osint.name'), t('osint.funktion'), t('osint.seit'), t('osint.bis'), t('osint.wohnort')], people.map((p) => h('tr', { class: p.until ? 'inactive' : '' },
        h('td', {}, p.until ? p.name : h('strong', {}, p.name)), h('td', { class: 'small' }, p.role || '–'), h('td', { class: 'nowrap' }, dateDe(p.since) || '–'),
        h('td', { class: 'nowrap' }, p.until ? dateDe(p.until) : t('osint.imAmt')), h('td', { class: 'small' }, p.city || '–'))))] : null,
      r.owners?.length ? [h('h4', { class: 'sub-head' }, t('osint.gesellschafter')), table([t('osint.name'), t('osint.anteil'), t('osint.sitz'), t('osint.seit')], r.owners.map((o) => h('tr', {},
        h('td', {}, h('strong', {}, o.name), h('small', { class: 'muted block' }, o.kind === 'organisation' ? t('osint.gesellschaft') : t('osint.person'))),
        h('td', { class: 'n' }, o.share === null ? '–' : `${o.share.toLocaleString(locale())} %`),
        h('td', { class: 'small' }, [o.city, o.country].filter(Boolean).join(', ') || '–'), h('td', { class: 'nowrap' }, dateDe(o.since) || '–'))))] : null,
      r.financials?.length ? [h('h4', { class: 'sub-head' }, t('osint.kennzahlenJeGeschaeftsjahr')), table([t('osint.jahr'), t('osint.umsatz'), t('osint.ergebnis'), t('osint.eigenkapital2'), t('osint.bilanzsumme'), t('osint.mitarbeiter')],
        [...r.financials].reverse().map((row) => h('tr', {},
          h('td', {}, String(row.year)),
          ...['revenue', 'earnings', 'equity', 'total_assets'].map((key) => h('td', { class: `n ${row[key] < 0 ? 'neg' : ''}` }, money(row[key], cur))),
          h('td', { class: 'n' }, row.employees === null ? '–' : row.employees.toLocaleString(locale())))), 'fin')] : null,
      r.reports?.length ? h('details', {}, h('summary', {}, t('osint.offenlegungDerJahresabschluesse', { reportsCount: r.reports.length })),
        table([t('osint.abschluss'), t('osint.offengelegt'), t('osint.nachMonaten'), t('osint.abschlusspruefer')], [...r.reports].reverse().map((row) => h('tr', {},
          h('td', {}, t('osint.asOf', { day: dateDe(row.end) })), h('td', {}, dateDe(row.published) || '–'),
          h('td', { class: `n ${late(row) ? 'neg' : ''}` }, row.delay_months === null ? '–' : Math.round(row.delay_months).toLocaleString(locale())),
          h('td', { class: 'small' }, row.auditor || '–'))))) : null,
      (r.names?.length > 1 || r.addresses?.length > 1) ? h('details', {}, h('summary', {}, t('osint.veraenderungenImRegister')), h('ul', { class: 'plain' },
        r.names.length > 1 ? h('li', {}, h('strong', {}, t('osint.firmierung')), r.names.map((n) => `${n.name} (ab ${dateDe(n.since)})`).join(' → ')) : null,
        r.addresses.length > 1 ? h('li', {}, h('strong', {}, t('osint.sitz2')), r.addresses.map((x) => `${x.address || x.city} (ab ${dateDe(x.since)})`).join(' → ')) : null)) : null,
      s.register_alternatives?.length ? h('p', { class: 'note' }, icon('info', 14), h('span', {}, t('osint.aehnlichBenannteFirmenIm'), h('strong', {}, t('osint.notWord')), t('osint.evaluatedColon'),
        s.register_alternatives.map((c) => `${c.name} (${c.register}, ${c.court})`).join('; '), '.')) : null));
  } else if (s.register?.candidates?.length) {
    panels.unshift(h('section', { class: 'panel glass pick-panel' }, h('h3', {}, icon('building', 17), s.register.ambiguous ? t('osint.welcheFirmaIstGemeint') : t('osint.aehnlicheFirmenImHandelsregister')),
      h('p', { class: 'muted small' }, s.register.ambiguous ? t('osint.mehrereFirmenTragenDiesen') : t('osint.unterDiesemNamenGibt')),
      h('ul', { class: 'candidates' }, s.register.candidates.map((c) => h('li', {}, h('div', { class: 'candidate glass' },
        h('span', {}, h('strong', {}, c.name), h('small', { class: 'muted block' }, [c.address || c.city, c.purpose].filter(Boolean).join(' · '))),
        h('span', { class: 'cand-reg' }, h('span', { class: 'tag' }, c.register), h('small', { class: 'muted block' }, c.court)),
        c.active ? null : h('span', { class: 'badge failed' }, t('osint.geloescht')),
        h('button', { class: 'btn primary', type: 'button', onClick: () => result.onPick?.(c) }, t('osint.dieseFirmaPruefen'))))))));
  } else if (s.register && !s.register.configured) {
    panels.push(h('div', { class: 'callout glass' }, icon('info', 17), h('span', {}, h('strong', {}, t('osint.dasHandelsregisterIstNicht')),
      t('osint.mitEinemSchluesselFuer'),
      state.user.role === 'admin' ? [' ', h('a', { href: '#/einstellungen?tab=schluessel&key=openregister_api_key' }, t('osint.schluesselHinterlegen'))] : t('osint.einAdministratorKannDen'))));
  }
  if (s.consistency?.rows?.length) {
    const c = s.consistency;
    const verdict = { ok: [t('osint.stimmtUeberein'), 'ok'], abweichung: ['weicht ab', 'failed'], einzeln: [t('osint.nurEineQuelle'), ''] };
    panels.push(panel(t('osint.quellenabgleichVonWeichenAb', { differing: c.differing, compared: c.compared }), 'layers',
      h('p', { class: 'muted small' }, t('osint.dieselbeAngabeAusMehreren')),
      table([t('osint.merkmal'), t('osint.werteJeQuelle'), t('osint.urteil')], c.rows.map((row) => h('tr', { class: `match-${row.status}` },
        h('td', {}, h('strong', {}, row.field)),
        h('td', {}, h('ul', { class: 'match-values' }, row.values.map((v) => h('li', { class: v.differs ? 'differs' : '' }, h('span', {}, v.value), h('small', { class: 'muted' }, v.source)))),
          row.note ? h('small', { class: 'muted block' }, row.note) : null),
        h('td', {}, h('span', { class: `badge ${verdict[row.status]?.[1] || ''}` }, verdict[row.status]?.[0] || row.status)))), 'match')));
  }
  if (s.vat) {
    panels.push(panel(t('osint.ustIdNr'), 'calc', h('p', { class: s.vat.valid ? 'ok-line' : 'form-error' }, icon(s.vat.valid ? 'check' : 'alert', 15), t('osint.istLautVIES', { vat_id: s.vat.vat_id, v2: s.vat.valid ? t('osint.gueltig') : t('osint.ungueltig') })),
      s.vat.name ? h('p', { class: 'muted small' }, `${s.vat.name}, ${s.vat.address}`) : h('p', { class: 'muted small' }, t('osint.derMitgliedstaatUebermitteltKeinen'))));
  }
  if (s.news?.articles?.length) {
    panels.push(panel(t('osint.presseArtikelMonate', { total: s.news.total, months: s.news.months }), 'notes', h('ul', { class: 'articles' }, s.news.articles.slice(0, 12).map((article) => h('li', { class: article.flags.length ? 'flagged' : '' },
      h('a', { href: article.url, target: '_blank', rel: 'noopener noreferrer' }, article.title || article.url),
      h('small', { class: 'muted' }, `${article.date} · ${article.domain}${article.country ? ` · ${article.country}` : ''}`),
      article.flags.length ? h('span', { class: 'tag-cloud' }, article.flags.map((flag) => h('span', { class: 'tag warn' }, flag))) : null)))));
  }
  if (s.lookalikes) {
    const rows = s.lookalikes.registered;
    panels.push(panel(t('osint.verwechselbareDomainsVonRegistriert', { rowsCount: rows.length, checked: s.lookalikes.checked }), 'radar',
      rows.length ? table([t('osint.domain'), t('osint.art'), t('osint.website'), t('osint.eMail'), t('osint.risiko')], rows.map((row) => h('tr', {},
        h('td', {}, h('strong', {}, row.display), row.display !== row.domain ? h('small', { class: 'muted block' }, row.domain) : null),
        h('td', { class: 'small' }, row.type), h('td', {}, row.a.length ? row.a.join(', ') : '–'), h('td', {}, row.mx ? h('span', { class: 'badge failed' }, t('osint.empfaengtEMails')) : '–'),
        h('td', {}, h('span', { class: `sev sev-${row.risk}` }, row.same_ns ? t('osint.probablyOwn') : SEVERITY[row.risk])))))
        : h('p', { class: 'ok-line' }, icon('check', 15), t('osint.keineDerGeprueftenSchreibvarianten'))));
  }
  if (s.dns?.exists) {
    const d = s.dns; const m = s.mail || {};
    panels.push(panel(t('osint.dnsUndEMail2'), 'mail', h('dl', { class: 'facts wide' },
      h('dt', {}, t('osint.aAAAA')), h('dd', {}, [...d.a, ...d.aaaa].join(', ') || '–'),
      h('dt', {}, t('osint.mailserver')), h('dd', {}, d.mx.map((x) => `${x.host} (${x.pref})`).join(', ') || t('osint.none')),
      h('dt', {}, t('osint.nameserver')), h('dd', {}, d.ns.join(', ')),
      h('dt', {}, 'SPF'), h('dd', {}, m.spf ? h('code', {}, m.spf.record) : '–', m.spf ? h('small', { class: 'muted block' }, t('osint.von10DNSAbfragen', { lookups_total: m.spf.lookups_total })) : null),
      h('dt', {}, 'DMARC'), h('dd', {}, m.dmarc ? h('code', {}, m.dmarc.record) : '–'),
      h('dt', {}, 'DNSSEC'), h('dd', {}, d.dnssec ? t('osint.active') : t('osint.nichtAktiv')),
      h('dt', {}, t('osint.mtaSTSTLSRPT')), h('dd', {}, `${m.mta_sts ? 'ja' : 'nein'} / ${m.tls_rpt ? 'ja' : 'nein'}`),
      h('dt', {}, 'CAA'), h('dd', {}, d.caa.join(', ') || '–'))));
  }
  if (s.certificates?.total) {
    const c = s.certificates;
    panels.push(panel(t('osint.zertifikateUndSubdomains2', { subdomain_count: c.subdomain_count }), 'lock',
      h('p', { class: 'muted small' }, t('osint.zertifikateInDenTransparenz', { total: c.total, valid: c.valid, v3: c.first_seen || '–', map: c.issuers.map(([n, k]) => `${n} (${k})`).join(', ') })),
      h('div', { class: 'tag-cloud' }, c.subdomains.slice(0, 80).map((name) => h('span', { class: 'tag' }, name)))));
  }
  if (s.web?.reachable) {
    const w = s.web;
    const labels = { 'strict-transport-security': 'HSTS', 'content-security-policy': t('osint.contentSecurityPolicy'), 'x-frame-options': t('osint.xFrameOptions'), 'x-content-type-options': t('osint.xContentTypeOptions'), 'referrer-policy': t('osint.referrerPolicy'), 'permissions-policy': t('osint.permissionsPolicy') };
    panels.push(panel(t('osint.website'), 'globe', h('p', { class: 'small' }, h('a', { href: w.url, target: '_blank', rel: 'noopener noreferrer' }, w.title || w.url), t('osint.status2', { status: w.status }), w.server ? t('osint.server', { server: w.server }) : '', w.generator ? ` · ${w.generator}` : ''),
      h('ul', { class: 'checks' }, Object.entries(labels).map(([key, label]) => h('li', { class: w.headers[key] ? 'yes' : 'no' }, icon(w.headers[key] ? 'check' : 'x', 14), label))),
      h('p', { class: 'muted small' }, t('osint.httpHTTPSSecurityTxt', { v1: w.http_redirects_to_https === null ? t('osint.nichtGeprueft') : w.http_redirects_to_https ? t('osint.redirects') : t('osint.keineUmleitung'), v2: w.security_txt ? w.security_txt.contact.join(', ') : t('osint.missing') }))));
  }
  if (s.network || s.asn) {
    const n = s.network || {}; const a = s.asn || {};
    panels.push(panel(t('osint.netz'), 'server', h('dl', { class: 'facts wide' },
      n.name ? [h('dt', {}, t('osint.netz')), h('dd', {}, `${n.name} (${n.cidr || n.range})`)] : null, n.holder ? [h('dt', {}, t('osint.inhaber')), h('dd', {}, n.holder)] : null,
      a.asn ? [h('dt', {}, t('osint.autonomesSystem')), h('dd', {}, `AS${a.asn} ${a.as_name}`)] : null, n.country ? [h('dt', {}, t('osint.land')), h('dd', {}, n.country)] : null,
      n.abuse_email ? [h('dt', {}, t('osint.missbrauchMelden')), h('dd', {}, h('a', { href: `mailto:${n.abuse_email}` }, n.abuse_email))] : null,
      s.ptr?.length ? [h('dt', {}, t('osint.reverseDNS')), h('dd', {}, s.ptr.join(', '))] : null)));
  }
  if (s.file) {
    const f = s.file;
    panels.push(panel(t('osint.metadaten', { name: f.name }), 'file', h('dl', { class: 'facts wide' }, Object.entries(f.fields || {}).map(([k, v]) => [h('dt', {}, k), h('dd', {}, v)])),
      f.gps ? h('p', { class: 'form-error' }, icon('alert', 14), t('osint.gpsPosition', { lat: f.gps.lat, lon: f.gps.lon }), mapLink(f.gps)) : null,
      f.cleanable === false && f.media ? h('p', { class: 'note' }, icon('info', 14), f.media === 'image' ? t('osint.fuerDiesesFormatGibt') : t('osint.videosUndAudioBereinigt')) : null,
      f.paths?.length ? h('div', { class: 'tag-cloud' }, f.paths.map((p) => h('span', { class: 'tag warn' }, p))) : null));
  }
  if (s.imprint && 'found' in s.imprint && s.imprint.reachable !== false) {
    const imp = s.imprint;
    const address = [imp.co, imp.street, [imp.postal_code, imp.city].filter(Boolean).join(' ')].filter(Boolean).join(', ');
    panels.push(panel(t('osint.impressum'), 'doc', imp.found ? [
      h('dl', { class: 'facts wide' },
        imp.name ? [h('dt', {}, t('osint.firma')), h('dd', {}, imp.name)] : null,
        address ? [h('dt', {}, t('osint.anschrift')), h('dd', {}, address)] : null,
        imp.register_number ? [h('dt', {}, t('osint.register')), h('dd', {}, `${imp.register_type || 'HRB'} ${imp.register_number}${imp.register_court ? `, ${imp.register_court}` : ''}`)] : null,
        imp.vat_id ? [h('dt', {}, t('osint.ustIdNr')), h('dd', {}, imp.vat_id)] : null,
        imp.management?.length ? [h('dt', {}, t('osint.vertretung')), h('dd', {}, imp.management.join(', '))] : null,
        imp.phone || imp.email ? [h('dt', {}, t('osint.kontakt')), h('dd', {}, [imp.phone, imp.email].filter(Boolean).join(' · '))] : null),
      imp.address_from ? h('p', { class: 'note' }, icon('info', 14), t('osint.dasImpressumNenntKeine', { address_from: imp.address_from })) : null,
      h('p', { class: 'muted small' }, t('osint.gelesenMit', { v1: imp.method || t('osint.regeln'), v2: imp.ai_model ? ` (${imp.ai_model})` : '' }),
        imp.ai_fields?.length ? t('osint.perKIErgaenztJede', { ai_fields: imp.ai_fields.join(', ') }) : '',
        ' · ', h('a', { href: imp.url, target: '_blank', rel: 'noopener noreferrer' }, t('osint.impressumOeffnen')))]
      : h('p', { class: 'note warn' }, icon('alert', 14), t('osint.aufDerWebsiteWurde'))));
  }
  if (s.social && (s.social.profiles?.length || s.social.placeholders?.length || Object.keys(s.social.wikidata || {}).length)) {
    const so = s.social;
    const rows = [
      ...(so.profiles || []).map((p) => h('tr', {}, h('td', {}, h('strong', {}, p.label)), h('td', {}, p.handle),
        h('td', {}, p.fits === false ? h('span', { class: 'badge pending' }, t('osint.fremderName')) : h('span', { class: 'badge ok' }, t('osint.fits'))),
        h('td', { class: 'url-cell' }, h('a', { href: p.url, target: '_blank', rel: 'noopener noreferrer' }, p.url)))),
      ...(so.placeholders || []).map((p) => h('tr', {}, h('td', {}, h('strong', {}, p.label)), h('td', {}, t('osint.platzhalter')),
        h('td', {}, h('span', { class: 'badge failed' }, t('osint.vorlage'))), h('td', { class: 'url-cell' }, p.url))),
      ...Object.entries(so.wikidata || {}).map(([platform, v]) => h('tr', {}, h('td', {}, t('osint.wikidata', { platform })), h('td', {}, v.handle), h('td', {}, '–'),
        h('td', { class: 'url-cell' }, v.url ? h('a', { href: v.url, target: '_blank', rel: 'noopener noreferrer' }, v.url) : '–')))];
    panels.push(panel(t('osint.socialMedia'), 'users', table([t('osint.netzwerk'), t('osint.profil'), t('osint.name'), t('osint.adresse')], rows),
      h('p', { class: 'muted small' }, t('osint.profileDieDieFirma'),
        so.person_profiles ? t('osint.verlinktePersonenprofileWurdenBewusst', { person_profiles: so.person_profiles }) : '')));
  }
  if (s.tenders && 'found' in s.tenders) {
    const item = s.tenders;
    panels.push(panel(t('osint.euAusschreibungenTED'), 'landmark',
      item.items?.length ? [
        h('div', { class: 'kpis' },
          h('div', { class: 'kpi' }, h('span', { class: 'kpi-label' }, t('osint.zuschlaege')), h('strong', { class: 'kpi-value' }, String(item.awards))),
          h('div', { class: 'kpi' }, h('span', { class: 'kpi-label' }, t('osint.summe')), h('strong', { class: 'kpi-value small' }, item.award_value ? money(item.award_value, 'EUR') : '–')),
          item.as_buyer ? h('div', { class: 'kpi' }, h('span', { class: 'kpi-label' }, t('osint.alsAuftraggeber')), h('strong', { class: 'kpi-value' }, String(item.as_buyer))) : null),
        table([t('osint.datum'), t('osint.auftraggeber'), t('osint.gegenstand'), t('osint.wert'), t('osint.zuordnung')], item.items.slice(0, 12).map((i) => h('tr', {},
          h('td', {}, i.date ? dateDe(i.date) : '–'), h('td', {}, i.buyer, h('small', { class: 'muted block' }, i.role)),
          h('td', {}, i.url ? h('a', { href: i.url, target: '_blank', rel: 'noopener noreferrer' }, i.title) : i.title),
          h('td', { class: 'n' }, i.value ? money(i.value, i.currency || 'EUR') : '–'), h('td', { class: 'small' }, i.matched_by))))]
        : h('p', { class: 'muted' }, t('osint.keineBekanntmachungenDieSicher')),
      item.unassigned_count ? h('p', { class: 'note' }, icon('info', 14), t('osint.bekanntmachungEnMitAehnlichem', { unassigned_count: item.unassigned_count })) : null,
      h('p', { class: 'muted small' }, t('osint.quelleTEDSupplementZum'))));
  }
  if (s.wikidata?.found) {
    const w = s.wikidata;
    const rows = [[t('osint.beschreibung'), w.description], [t('osint.gegruendet'), w.inception], [t('osint.hauptsitz'), [w.hq, w.country].filter(Boolean).join(', ')],
      [t('osint.branche'), (w.industry || []).join(', ')], [t('osint.rechtsform'), w.legal_form], [t('osint.leitung'), (w.ceo || []).join(', ')],
      [t('osint.mutterEigentuemer'), [...new Set([...(w.parent || []), ...(w.owner || [])])].join(', ')],
      [t('osint.mitarbeiter'), w.employees ? `${Math.round(w.employees.value).toLocaleString(locale())}${w.employees.year ? ` (${w.employees.year})` : ''}` : ''],
      [t('osint.umsatz'), w.revenue ? `${money(w.revenue.value, w.revenue.currency)}${w.revenue.year ? ` (${w.revenue.year})` : ''}` : ''],
      ['ISIN', w.isin], ['LEI', w.lei], [t('osint.boerse'), (w.exchange || []).join(', ')]].filter(([, v]) => v);
    panels.push(panel(t('osint.wikidata2', { name: w.name }), 'globe',
      h('dl', { class: 'facts wide' }, rows.map(([k, v]) => [h('dt', {}, k), h('dd', {}, v)])),
      w.subsidiaries?.length ? [h('h4', { class: 'sub-head' }, t('osint.toechter2', { subsidiariesCount: w.subsidiaries.length })), h('div', { class: 'tag-cloud' }, w.subsidiaries.map((item) => h('span', { class: 'tag' }, item)))] : null,
      h('div', { class: 'row' },
        h('a', { class: 'btn', href: w.url, target: '_blank', rel: 'noopener noreferrer' }, icon('external', 14), t('osint.wikidata3', { id: w.id })),
        w.wikipedia ? h('a', { class: 'btn', href: w.wikipedia, target: '_blank', rel: 'noopener noreferrer' }, icon('book', 14), t('osint.wikipedia')) : null,
        w.website ? h('a', { class: 'btn', href: w.website, target: '_blank', rel: 'noopener noreferrer' }, icon('globe', 14), t('osint.website')) : null),
      h('p', { class: 'muted small' }, t('osint.gemeinschaftlichGepflegteOffeneDaten'))));
  }
  if (s.breaches) {
    const b = s.breaches;
    panels.push(panel(t('osint.bekannteDatenlecks'), 'lock',
      b.items?.length ? table([t('osint.dienst'), t('osint.datum'), t('osint.konten'), t('osint.abgeflossen')], b.items.slice(0, 8).map((x) => h('tr', {},
        h('td', {}, h('a', { href: x.url, target: '_blank', rel: 'noopener noreferrer' }, x.title)),
        h('td', {}, x.date ? new Date(x.date).toLocaleDateString(locale()) : '–'),
        h('td', { class: 'n' }, x.count.toLocaleString(locale())),
        h('td', {}, (x.data_de || x.data).slice(0, 5).join(', ')))))
        : h('p', { class: 'muted' }, t('osint.fuerIstKeinEinbruch', { domain: b.domain })),
      h('p', { class: 'muted small' }, t('osint.quelle3'), h('a', { href: 'https://haveibeenpwned.com/', target: '_blank', rel: 'noopener noreferrer' }, t('osint.haveIBeenPwned')), t('osint.ccBY40'))));
  }
  if (s.links?.length) {
    panels.push(panel(t('osint.selbstNachschlagen'), 'external', h('p', { class: 'muted small' }, t('osint.dieseRegisterBietenKeine')),
      h('div', { class: 'row' }, s.links.map((link) => h('a', { class: 'btn', href: link.url, target: '_blank', rel: 'noopener noreferrer' }, icon('external', 14), link.label)))));
  }
  void onCite;
  return panels;
}

/** Firmensitz als drehbares 3D-Modell: OpenStreetMap-Gebäude auf dem amtlichen Luftbild, Straßenfotos als Kamerapunkte
 *  und daneben der Abgleich, ob Karte und Bilder dasselbe zeigen. */
function sitePanel(site, name, caseId, view, showSource) {
  if (!site) return null;
  const missing = (title, text, ...more) => h('section', { class: 'panel glass site site-missing' },
    h('h3', {}, icon('globe', 17), t('osint.firmensitzIn3D')),
    h('div', { class: 'missing-box' }, icon('alert', 20), h('div', {}, h('strong', {}, title), h('p', { class: 'muted small' }, text), ...more)));
  if (!site.found) {
    return site.reason === 'anschrift'
      ? missing(t('osint.keinModellDieAnschrift'),
        t('osint.gisHatInMehreren', { address: site.address }),
        h('a', { class: 'btn small', href: `https://www.openstreetmap.org/search?query=${encodeURIComponent(site.address)}`, target: '_blank', rel: 'noopener noreferrer' }, icon('external', 13), t('osint.selbstAufDerKarte')))
      : missing(t('osint.keinModellEsLiegt'),
        t('osint.wederDasHandelsregisterNoch'));
  }
  if (site.coarse) {
    return missing(t('osint.keinGebaeudemodellAnschriftNur'),
      t('osint.strasseUndHausnummerVon', { address: site.address }),
      h('a', { class: 'btn small', href: site.map_url, target: '_blank', rel: 'noopener noreferrer' }, icon('external', 13), t('osint.ortAufDerKarte')));
  }
  if (site.degraded && !(site.counts?.buildings > 0)) {
    return missing(t('osint.modellNochUnvollstaendigDie'),
      t('osint.dieAnschriftIstGefunden', { degraded: site.degraded }),
      h('a', { class: 'btn small', href: site.map_url, target: '_blank', rel: 'noopener noreferrer' }, icon('external', 13), t('osint.aufDerKarte')));
  }
  const hq = site.hq;
  const about = hq && !hq.levels_known ? t('osint.aboutPrefix') : '';
  const n = (value) => Math.round(value).toLocaleString(locale());
  const de = (day) => (day ? day.split('-').reverse().join('.') : t('osint.datumUnbekannt'));
  const photos = view?.photos || [];
  const check = view?.assessment && !view.assessment.error ? view.assessment : null;
  const ground = site.ground;
  const sub = [ground ? t('osint.openstreetmapGebaeudeAufAmtlichem', { state: ground.state }) : t('osint.berechnetAusOffenenKartendaten', { address: site.address }),
    view ? (photos.length ? `${photos.length} ${photos.length === 1 ? t('osint.strassenfoto') : t('osint.strassenfotos')}` : t('osint.keineStrassenfotosInDer')) : null,
    check ? t('osint.abgeglichenVon', { model: check.model }) : null].filter(Boolean).join(' · ');

  const cards = new Map();
  let viewer = null;
  const mark = (number) => {
    cards.forEach((card, key) => card.classList.toggle('active', key === number));
    const card = cards.get(number);
    if (card) card.scrollIntoView({ behavior: 'smooth', block: 'nearest', inline: 'nearest' });
  };
  viewer = siteViewer(site, { title: name, fallback: `/api/osint/cases/${caseId}/site.png`,
    onPin: (number) => { viewer.focusPin(number); mark(number); } });

  // Abgleich: was sagt die Karte, was zeigen Luftbild und Fotos?
  const verdict = (ok) => (ok === true ? h('span', { class: 'tag ok' }, icon('check', 12), ` ${t('osint.fits')}`)
    : ok === false ? h('span', { class: 'tag warn' }, icon('alert', 12), ` ${t('osint.differs')}`) : h('span', { class: 'tag' }, t('osint.openWord')));
  const FOOT_OK = { passt: true, groesser: false, kleiner: false, verschoben: false, kein_gebaeude: false };
  const compare = check && hq ? h('div', { class: 'site-compare' },
    h('h4', {}, icon('layers', 14), t('osint.abgleichOpenStreetMapBilder')),
    h('div', { class: 'cmp-row' }, h('span', { class: 'cmp-label' }, t('osint.nutzung')),
      h('span', { class: 'cmp-values' }, h('span', {}, h('small', {}, t('osint.karte')), hq.kind_label), h('span', {}, h('small', {}, t('osint.bilder')), check.building_label)),
      verdict(view.osm_match)),
    check.footprint ? h('div', { class: 'cmp-row' }, h('span', { class: 'cmp-label' }, t('osint.grundriss')),
      h('span', { class: 'cmp-values' }, h('span', {}, check.footprint_label), check.footprint_note ? h('small', { class: 'muted' }, check.footprint_note) : null),
      verdict(FOOT_OK[check.footprint])) : null,
    h('div', { class: 'cmp-row' }, h('span', { class: 'cmp-label' }, t('osint.firmenangaben')),
      h('span', { class: 'cmp-values' }, h('span', {}, check.fits_label), check.reason ? h('small', { class: 'muted' }, check.reason) : null),
      verdict(check.fits === 'passt' ? true : check.fits === 'passt_nicht' ? false : null)),
    h('div', { class: 'cmp-row' }, h('span', { class: 'cmp-label' }, t('osint.firmenschild')),
      h('span', { class: 'cmp-values' }, h('span', {}, check.company_sign ? `„${check.company_sign}“` : t('osint.nichtZuSehen'))),
      verdict(check.company_sign ? true : null)),
    check.description ? h('p', { class: 'small cmp-desc' }, check.description) : null,
    check.notes?.length ? h('div', { class: 'tag-cloud' }, check.notes.map((note) => h('span', { class: 'tag' }, note))) : null)
    : view?.assessment?.error ? h('p', { class: 'note warn' }, icon('alert', 14), view.assessment.error) : null;

  const strip = photos.length ? h('div', { class: 'site-photos' }, photos.map((photo) => {
    const card = h('figure', { class: 'site-photo', 'data-pin': String(photo.n) },
      h('a', { class: 'site-photo-img', href: photo.url, target: '_blank', rel: 'noopener noreferrer' },
        h('img', { src: photo.thumb, alt: t('osint.strassenfoto2', { n: photo.n, provider: photo.provider }), loading: 'lazy' }),
        h('span', { class: 'pin-badge' }, String(photo.n))),
      h('figcaption', {},
        h('div', { class: 'row' }, h('strong', {}, de(photo.captured)), h('span', { class: 'muted small' }, `${photo.distance} m`),
          photo.facing ? h('span', { class: 'tag ok' }, t('osint.blickAufsGebaeude')) : null, photo.cite ? cites([photo.cite], showSource) : null),
        h('p', { class: 'muted small' }, `${photo.provider}${photo.author ? ` · ${photo.author}` : ''} · ${photo.license}`),
        h('button', { type: 'button', class: 'btn small', onClick: () => { viewer.focusPin(photo.n); mark(photo.n); } }, icon('radar', 13), t('osint.blickVonHier'))));
    cards.set(photo.n, card);
    return card;
  })) : null;

  return h('section', { class: 'panel glass site' },
    h('div', { class: 'finance-head' },
      h('div', {}, h('h3', {}, icon('globe', 17), t('osint.firmensitzIn3D')), h('p', { class: 'muted small' }, sub)),
      h('a', { class: 'btn', href: site.map_url, target: '_blank', rel: 'noopener noreferrer' }, icon('external', 14), t('osint.aufDerKarte'))),
    h('div', { class: 'site-body' },
      viewer,
      h('div', { class: 'site-facts' },
        hq ? h('div', { class: 'kpis' },
          h('div', { class: 'kpi wide' }, h('span', { class: 'kpi-label' }, t('osint.gebaeudeAmSitz')), h('strong', { class: 'kpi-value small' }, hq.name || hq.kind_label), h('span', { class: 'trend' }, t('osint.nutzungLautKarte', { kind_label: hq.kind_label }))),
          h('div', { class: 'kpi' }, h('span', { class: 'kpi-label' }, t('osint.geschosse')), h('strong', { class: 'kpi-value' }, `${about ? '≈ ' : ''}${hq.levels}`), h('span', { class: 'trend' }, t('osint.metersHigh', { about: about || t('osint.roughlyPrefix'), m: n(hq.height) }))),
          h('div', { class: 'kpi' }, h('span', { class: 'kpi-label' }, t('osint.grundflaeche')), h('strong', { class: 'kpi-value' }, `${n(hq.footprint)} m²`), h('span', { class: 'trend' }, t('osint.mGeschossflaeche', { n: n(hq.floor_area) }))))
          : h('p', { class: 'note warn' }, icon('alert', 14), t('osint.anDieserAnschriftIst')),
        compare,
        view && !ground && view.ortho_note ? h('p', { class: 'note' }, icon('info', 14), view.ortho_note) : null)),
    strip,
    view?.photos_old ? h('p', { class: 'note' }, icon('info', 14), t('osint.dieStrassenfotosSindAelter')) : null,
    h('p', { class: 'muted small' }, t('osint.gebaeudeImUmkreisVon', { v1: site.counts?.buildings ?? 0, radius: site.radius, v3: photos.length ? t('osint.einKlickAufEine') : '' })),
    h('p', { class: 'muted small' }, t('osint.gebaeude', { attribution: site.attribution }), ground ? t('osint.luftbild', { credit: ground.credit, license: ground.license }) : '',
      view?.ortho?.cite ? cites([view.ortho.cite], showSource) : null,
      view ? t('osint.nurGespeicherteAufnahmenKeine') : ''));
}

/** Bilder der Website: Vorschau, KI-Beschreibung, Metadaten und Fundstellen der Rückwärtssuche. */
function imagesPanel(images) {
  if (!images?.items?.length) return null;
  const info = [t('osint.bilder2', { itemsCount: images.items.length }), images.vision ? t('osint.beschriebenVon', { model: images.vision.model }) : t('osint.ohneKIBildanalyse'),
    images.reverse ? t('osint.rueckwaertsGesucht', { searched: images.reverse.searched }) : t('osint.ohneRueckwaertssuche')].join(' · ');
  return h('section', { class: 'panel glass images-panel' },
    h('div', { class: 'finance-head' }, h('div', {}, h('h3', {}, icon('image', 17), t('osint.bilderDerWebsite')), h('p', { class: 'muted small' }, info))),
    h('div', { class: 'image-grid' }, images.items.map((img) => {
      const v = img.vision || {};
      const flags = [
        img.stock?.length ? h('span', { class: 'tag warn' }, t('osint.bildagentur', { stock: img.stock.join(', ') })) : null,
        img.reverse?.elsewhere?.length ? h('span', { class: 'tag warn' }, t('osint.auchAuf', { slice: img.reverse.elsewhere.slice(0, 2).join(', ') })) : null,
        img.gps ? h('span', { class: `tag ${img.gps_km > 30 ? 'warn' : ''}` }, img.gps_km !== undefined ? t('osint.gpsKmVomSitz', { gps_km: Math.round(img.gps_km) }) : t('osint.gpsPosition2')) : null,
        v.stock_look && !img.stock?.length ? h('span', { class: 'tag' }, t('osint.wirktWieStockfoto')) : null,
        ...(v.seals || []).map((seal) => h('span', { class: 'tag' }, seal)),
        img.reverse && !img.reverse.error && !img.stock?.length && !img.reverse.elsewhere?.length ? h('span', { class: 'tag ok' }, t('osint.foundNowhereElse')) : null,
      ].filter(Boolean);
      return h('figure', { class: 'web-image' },
        h('a', { href: img.url, target: '_blank', rel: 'noopener noreferrer' }, h('img', { src: img.thumb, alt: img.alt || img.id, loading: 'lazy' })),
        h('figcaption', {},
          h('div', { class: 'row' }, h('strong', {}, img.id), v.kind_label ? h('span', { class: 'badge' }, v.kind_label) : null, h('span', { class: 'muted small' }, t('osint.seite', { page_kind: img.page_kind }))),
          v.description ? h('p', { class: 'small' }, v.description) : img.alt ? h('p', { class: 'small muted' }, img.alt) : null,
          v.text ? h('p', { class: 'small muted' }, t('osint.textImBild', { text: v.text })) : null,
          flags.length ? h('div', { class: 'tag-cloud' }, flags) : null,
          Object.keys(img.exif || {}).length ? h('p', { class: 'small muted' }, Object.entries(img.exif).map(([k, val]) => `${k}: ${val}`).join(' · ')) : null));
    })),
    h('p', { class: 'muted small' }, t('osint.vorschaubilderOhneMetadatenDie')));
}

/** KI-Analyse: Zusammenhänge zwischen den Befunden – klar als Einschätzung eines Sprachmodells gekennzeichnet. */
function aiPanel(ai) {
  if (!ai || (!ai.summary && !ai.items?.length)) return null;
  const WEIGHT = { hoch: 'hoch', mittel: 'mittel', niedrig: 'niedrig' };
  return h('section', { class: 'panel glass ai-panel' },
    h('div', { class: 'finance-head' },
      h('div', {}, h('h3', {}, icon('spark', 17), t('osint.kiAnalyse')), h('p', { class: 'muted small' }, t('osint.verbindetDieBefundeAendert', { v1: ai.provider_label || ai.provider, model: ai.model }))),
      h('span', { class: 'badge' }, `${ai.items?.length || 0} ${ai.items?.length === 1 ? t('osint.zusammenhang') : t('osint.zusammenhaenge')}`)),
    ai.summary ? h('p', { class: 'ai-summary' }, ai.summary) : null,
    ai.items?.length ? h('ol', { class: 'findings ai-items' }, ai.items.map((item) => h('li', { class: `finding sev-${WEIGHT[item.weight] || 'info'}` },
      h('div', { class: 'finding-head' }, h('span', { class: `sev sev-${WEIGHT[item.weight] || 'info'}` }, t('osint.gewicht', { weight: SEVERITY[item.weight] || item.weight })), h('span', { class: 'tag' }, t('osint.sicherheit', { confidence: item.confidence })), h('strong', {}, item.title)),
      h('p', {}, item.text),
      h('p', { class: 'refs' }, h('span', { class: 'muted' }, t('osint.stuetztSichAuf')), (item.refs || []).map((ref) => h('span', { class: 'tag' }, ref.label)))))) : null,
    ai.questions?.length || ai.steps?.length ? h('div', { class: 'ai-lists' },
      ai.questions?.length ? h('div', {}, h('h4', { class: 'sub-head' }, t('osint.rueckfragenAnDenGeschaeftspartner')), h('ul', {}, ai.questions.map((q) => h('li', {}, q)))) : null,
      ai.steps?.length ? h('div', {}, h('h4', { class: 'sub-head' }, t('osint.naechstePruefschritte')), h('ul', {}, ai.steps.map((q) => h('li', {}, q)))) : null) : null,
    h('p', { class: 'note' }, icon('info', 14), h('span', {}, t('osint.automatischeEinschaetzungEinesSprachmodells'),
      ai.dropped ? ` ${ai.dropped} ${ai.dropped === 1 ? t('osint.aussageOhneGueltigenBeleg') : t('osint.aussagenOhneGueltigenBeleg')} ${t('osint.discarded')}` : '')));
}

const SEV_RANK = { hoch: 0, mittel: 1, niedrig: 2, info: 3, ok: 4 };
const sharePct = (value) => (value === null || value === undefined ? t('osint.anteilUnbekannt') : `${Number(value).toLocaleString(locale(), { maximumFractionDigits: 1 })} %`);

/** Verknüpfte Recherchen: die Firmen einer geprüften Person bzw. die Recherche, aus der diese hier entstand. */
function linkedPanel(linked, kind) {
  if (!linked?.length) return null;
  const follow = linked.filter((item) => item.relation === 'folge');
  const title = kind === 'personcheck' && follow.length ? t('osint.firmenDerPersonAutomatisch', { followCount: follow.length }) : t('osint.verknuepfteRecherchen');
  return h('section', { class: 'panel glass linked-panel' },
    h('div', { class: 'finance-head' }, h('div', {}, h('h3', {}, icon('network', 17), title),
      h('p', { class: 'muted small' }, kind === 'personcheck' ? t('osint.zuJederAktivenFirma') : t('osint.dieseRechercheHaengtMit')))),
    h('div', { class: 'linked-cards' }, linked.map((item) => h('a', { class: `linked-card${item.running ? ' running' : ''}`, href: `#/recherche/${item.id}` },
      h('span', { class: 'kind-dot' }, icon(KIND_ICON[item.kind] || 'radar', 16)),
      h('span', { class: 'grow' }, h('strong', {}, item.target),
        h('small', { class: 'muted block' }, `${kindName(item.kind, item.kind_label)} · ${item.relation === 'ausgang' ? t('osint.ausgangsrecherche') : t('osint.folgepruefung')}`),
        item.summary && !item.running ? h('small', { class: 'muted block clamp' }, item.summary.replace(/^Risiko \w+ \(\d+\/100\) – /, '')) : null),
      item.running ? h('span', { class: 'badge pending' }, h('span', { class: 'spinner' }), t('osint.laeuft')) : item.status === 'fehler' ? h('span', { class: 'badge failed' }, t('osint.fehler')) : riskBadge(item.risk, item.score),
      icon('chevron', 14)))));
}

/** Spuren: was die Recherche gefunden hat und sich weiterzuverfolgen lohnt – ein Klick startet die Folgeprüfung. */
function leadsPanel(leads, linked, onStart) {
  leads = (leads || []).filter((lead, i, all) => all.findIndex((x) => x.kind === lead.kind && x.target.toLowerCase() === lead.target.toLowerCase()) === i);
  if (!leads.length) return null;
  const done = (lead) => (linked || []).find((item) => item.kind === lead.kind && item.target.toLowerCase() === lead.target.toLowerCase());
  const LABEL = { company: t('osint.firmaPruefen'), domain: t('osint.domainPruefen'), personcheck: t('osint.personPruefen'), ip: t('osint.ipPruefen') };
  return h('section', { class: 'panel glass leads-panel' },
    h('div', { class: 'finance-head' }, h('div', {}, h('h3', {}, icon('radar', 17), t('osint.spurenWeiterGraben', { leadsCount: leads.length })),
      h('p', { class: 'muted small' }, t('osint.wasDieseRechercheZutage')))),
    h('ul', { class: 'leads' }, leads.map((lead) => {
      const existing = done(lead);
      return h('li', { class: 'lead' },
        h('span', { class: 'kind-dot' }, icon(KIND_ICON[lead.kind] || 'radar', 16)),
        h('span', { class: 'grow' }, h('strong', {}, lead.target), h('small', { class: 'muted block' }, lead.reason)),
        existing ? h('a', { class: 'btn small', href: `#/recherche/${existing.id}` }, icon('check', 13), t('osint.bereitsGeprueft'))
          : h('button', { class: 'btn small', type: 'button', onClick: (event) => onStart(lead, event.currentTarget) }, icon(lead.kind === 'personcheck' ? 'user' : 'radar', 13), LABEL[lead.kind] || t('osint.pruefen')));
    })));
}

/** Querverbindungen: welcher Fund welches Werkzeug angestoßen hat – als Kette, dazu die zugeordneten Websites. */
const RELATION_BADGE = { gleich: 'ok', verbunden: 'pending', fremd: 'failed', verzeichnis: '', unklar: '', offline: '' };
const STEP_SEV = { ok: 'ok', hoch: 'hoch', mittel: 'mittel', niedrig: 'niedrig', info: 'info' };
function trailsPanel(trails, showSource) {
  if (!trails || !trails.steps?.length) return null;
  const table = (head, rows) => h('div', { class: 'table-wrap' }, h('table', { class: 'data compact' },
    h('thead', {}, h('tr', {}, head.map((title) => h('th', {}, title)))), h('tbody', {}, rows)));
  const sum = trails.summary || {};
  const sites = (trails.sites || []).filter((x) => x.relation !== 'offline');
  const mentions = trails.mentions || [];
  return h('section', { class: 'panel glass trails-panel' },
    h('div', { class: 'finance-head' }, h('div', {}, h('h3', {}, icon('network', 17), t('osint.querverbindungenDieWerkzeugeErgaenzen')),
      h('p', { class: 'muted small' }, t('osint.jederFundStoesstDie'))),
      h('span', { class: 'badge' }, `${trails.rounds || 1} ${trails.rounds === 1 ? t('osint.runde') : t('osint.runden')}`)),
    h('div', { class: 'kpis' },
      h('div', { class: 'kpi' }, h('span', { class: 'kpi-label' }, t('osint.schritte')), h('strong', { class: 'kpi-value' }, String(sum.steps ?? trails.steps.length))),
      h('div', { class: 'kpi' }, h('span', { class: 'kpi-label' }, t('osint.websitesZugeordnet')), h('strong', { class: 'kpi-value' }, String(sum.sites ?? sites.length))),
      h('div', { class: 'kpi' }, h('span', { class: 'kpi-label' }, t('osint.fundstellenImNetz')), h('strong', { class: 'kpi-value' }, String(sum.mentions ?? mentions.length))),
      h('div', { class: 'kpi' }, h('span', { class: 'kpi-label' }, t('osint.neueSpuren')), h('strong', { class: 'kpi-value' }, String(sum.leads ?? (trails.leads || []).length)))),
    trails.website ? h('p', { class: 'note ok-note' }, icon('globe', 14), h('span', {}, h('strong', {}, t('osint.websiteGefunden', { host: trails.website.host })), ` – ${trails.website.why}; ${trails.website.reason}.`)) : null,
    h('ol', { class: 'trail' }, trails.steps.map((st) => h('li', { class: `trail-step sev-${STEP_SEV[st.kind] || 'info'}` },
      h('span', { class: 'trail-dot' }, icon(st.icon || 'radar', 14)),
      h('div', { class: 'grow' },
        h('div', { class: 'row' }, h('small', { class: 'muted' }, t('osint.runde2', { n: st.n, v2: st.via ? ` ← ${st.via}` : '', round: st.round })), h('strong', {}, st.source), st.cite ? cites([st.cite], showSource) : null),
        h('div', { class: 'trail-found' }, st.found),
        h('small', { class: 'muted block' }, st.outcome))))),
    sites.length ? [h('h4', { class: 'sub-head' }, icon('globe', 14), t('osint.websitesUndIhreImpressen')),
      table([t('osint.domain'), t('osint.impressumNennt'), t('osint.zuordnung'), t('osint.gefundenUeber')], sites.map((x) => h('tr', {},
        h('td', {}, h('a', { href: x.url, target: '_blank', rel: 'noopener noreferrer' }, x.host)),
        h('td', {}, [x.name, x.address, x.register].filter(Boolean).join(', ') || '–', x.management?.length ? h('small', { class: 'muted block' }, t('osint.vertretung2', { management: x.management.join(', ') })) : null),
        h('td', {}, h('span', { class: `badge ${RELATION_BADGE[x.relation] || ''}` }, x.relation_label), x.reason ? h('small', { class: 'muted block' }, x.reason) : null),
        h('td', { class: 'small' }, x.why))))] : null,
    mentions.length ? [h('h4', { class: 'sub-head' }, icon('search', 14), t('osint.fundstellenImNetz')),
      h('ul', { class: 'plain trail-mentions' }, mentions.slice(0, 12).map((m) => h('li', {},
        h('span', { class: 'tag' }, m.anchor), ' ', h('a', { href: m.url, target: '_blank', rel: 'noopener noreferrer' }, m.title || m.host),
        h('small', { class: 'muted' }, ` · ${m.host}`), m.others?.length ? h('small', { class: 'block warn-text' }, t('osint.dortAuch', { others: m.others.join(', ') })) : null)))] : null,
    trails.search ? h('p', { class: 'muted small' }, icon('info', 13), t('osint.websuche', { search: trails.search })) : null,
    trails.notes?.length ? h('p', { class: 'muted small' }, trails.notes.slice(0, 3).join(' · ')) : null);
}

/** Nachrecherche: Eigentümerkette, weitere Firmen der Beteiligten, Firmen an derselben Anschrift. */
function digPanel(dig, showSource) {
  if (!dig || (!dig.owners?.length && !dig.people?.length && !dig.address)) return null;
  const owners = dig.owners || [];
  const people = dig.people || [];
  const addr = dig.address;
  const period = (row) => `${row.since ? row.since.slice(0, 4) : '?'}–${row.until ? row.until.slice(0, 4) : t('osint.today')}`;
  return h('section', { class: 'panel glass dig-panel' },
    h('div', { class: 'finance-head' }, h('div', {}, h('h3', {}, icon('layers', 17), t('osint.nachrechercheWerUndWas')),
      h('p', { class: 'muted small' }, t('osint.gisVerfolgtDieFunde'))),
      h('span', { class: 'badge' }, t('osint.tiefe', { level_label: dig.level_label }))),
    h('div', { class: 'dig-grid' },
      owners.length ? h('div', { class: 'dig-block' }, h('h4', { class: 'sub-head' }, icon('building', 14), t('osint.eigentuemerkette')),
        h('ul', { class: 'chain' }, owners.map((o) => h('li', { class: `chain-item level-${Math.min(o.level || 1, 3)}` },
          h('div', { class: 'row' }, h('strong', { class: 'grow' }, o.name), h('span', { class: 'tag' }, sharePct(o.share)),
            o.resolved ? h('span', { class: `badge ${o.status === 'active' ? 'ok' : 'failed'}` }, o.status_label || o.status) : null, o.source ? cites([o.source], showSource) : null),
          o.resolved ? h('small', { class: 'muted block' }, [o.register, o.city, o.management?.length ? t('osint.leitung2', { slice: o.management.slice(0, 3).join(', ') }) : null].filter(Boolean).join(' · ')) : h('small', { class: 'muted block' }, o.note || [o.country, t('osint.auszugNichtGelesen')].filter(Boolean).join(' · ')),
          o.open_insolvency ? h('span', { class: 'tag danger' }, icon('alert', 12), t('osint.insolvenzverfahrenOffen')) : null,
          o.owners?.length ? h('small', { class: 'muted block' }, t('osint.gehoert'), o.owners.map((x) => `${x.name} (${sharePct(x.share)})`).join(', ')) : null))),
        dig.ultimate?.length ? [h('h4', { class: 'sub-head' }, icon('user', 14), t('osint.natuerlichePersonenDahinter')),
          h('ul', { class: 'plain ultimate' }, dig.ultimate.map((p) => h('li', {}, h('strong', {}, p.name), t('osint.durchgerechnet', { sharePct: sharePct(p.share) }),
            p.via?.length ? h('small', { class: 'muted block' }, t('osint.ueber', { via: p.via.join(' → ') })) : h('small', { class: 'muted block' }, t('osint.directlyInvolved')))))] : null) : null,
      people.length ? h('div', { class: 'dig-block' }, h('h4', { class: 'sub-head' }, icon('users', 14), t('osint.beteiligteWoSieSonst')),
        people.map((p) => h('div', { class: 'dig-person' },
          h('div', { class: 'row' }, h('strong', { class: 'grow' }, p.name), h('span', { class: 'tag' }, p.role), p.source ? cites([p.source], showSource) : null),
          !p.found ? h('small', { class: 'muted block' }, p.note || t('osint.nichtWeiterverfolgt'))
            : p.others?.length ? [h('small', { class: 'muted block' }, t('osint.weitereAktiveFruehereFunktionen', { v1: p.active || 0, v2: p.ended || 0 })),
              h('ul', { class: 'plain others' }, p.others.slice(0, 6).map((row) => h('li', { class: row.active ? '' : 'inactive' },
                h('span', { class: 'grow' }, row.company, h('small', { class: 'muted' }, ` · ${row.role}`)), h('small', { class: 'muted nowrap' }, period(row)),
                row.open_insolvency ? h('span', { class: 'tag danger' }, t('osint.insolvenz')) : null))),
              p.others.length > 6 ? h('small', { class: 'muted block' }, t('osint.undWeitere', { v1: p.others.length - 6 })) : null]
              : h('small', { class: 'muted block' }, t('osint.lautRegisterInKeiner'))))) : null,
      addr ? h('div', { class: 'dig-block' }, h('h4', { class: 'sub-head' }, icon('globe', 14), t('osint.gleicheAnschrift'), addr.source ? cites([addr.source], showSource) : null),
        h('p', { class: 'small' }, addr.count ? t('osint.weitereAktiveLautRegister', { count: addr.count, v2: addr.count === 1 ? t('osint.firmaSitzt') : t('osint.firmenSitzen'), street: addr.street, postal_code: addr.postal_code, city: addr.city })
          : t('osint.keineWeitereAktiveFirma', { street: addr.street, postal_code: addr.postal_code, city: addr.city })),
        addr.companies?.length ? h('div', { class: 'tag-cloud' }, addr.companies.slice(0, 14).map((c) => h('span', { class: 'tag', title: c.purpose || '' }, c.name)),
          addr.count > 14 ? h('span', { class: 'tag' }, `+ ${addr.count - 14}`) : null) : null,
        addr.count >= 8 ? h('p', { class: 'note warn' }, icon('alert', 14), t('osint.vieleFirmenAnEiner')) : null) : null));
}

/** Sprungmarken zu den Abschnitten der Seite – entsteht aus den Überschriften, die tatsächlich da sind. */
function jumpNav(page) {
  page.querySelector('.jump-nav')?.remove();
  const heads = [...page.querySelectorAll('section.panel > h3, section.panel > .finance-head h3, details.panel > summary')];
  if (heads.length < 5) return;
  const nav = h('nav', { class: 'jump-nav glass', 'aria-label': t('osint.abschnitte') }, heads.map((head) => h('button', {
    type: 'button', onClick: () => head.closest('.panel').scrollIntoView({ behavior: 'smooth', block: 'start' }),
  }, ([...head.childNodes].filter((node) => node.nodeType === 3).map((node) => node.textContent).join(' ').trim() || head.textContent).split(/ \(|: | – /)[0].trim())));
  const anchor = page.querySelector('.summary, .person-inputs-view');
  if (anchor) anchor.after(nav);
}

async function renderCase(main, caseId) {
  const page = h('div', { class: 'page wide osint' });
  clear(main, page);
  let timer = 0;
  let data = await get(`/osint/cases/${caseId}`);
  const deepEl = deepPanel(data, meta);  // eigener Stand und eigene Abfrage, überlebt das Neuzeichnen

  const showSource = (n) => {
    const el = page.querySelector(`#quelle-${n}`);
    if (el) { el.scrollIntoView({ behavior: 'smooth', block: 'center' }); el.classList.add('flash'); setTimeout(() => el.classList.remove('flash'), 1400); }
  };

  async function pdf(event) {
    const button = event.currentTarget;
    button.disabled = true;
    try {
      const file = await post(`/osint/cases/${caseId}/report`);
      const link = h('a', { href: file.url, download: file.name });
      document.body.append(link); link.click(); link.remove();
      toast(t('osint.wirdHeruntergeladen', { name: file.name, bytes: bytes(file.size) }));
    } catch (error) { toast(error.message, 'error'); }
    button.disabled = false;
  }

  async function cleanCopy() {
    const file = window.__aegisLastFile;
    if (!file || file.name !== data.target) { toast(t('osint.bitteDieDateiAuf'), 'error'); return; }
    const form = new FormData();
    form.append('file', file);
    try {
      const cleaned = await api('/osint/file/clean', { method: 'POST', form });
      const link = h('a', { href: cleaned.url, download: cleaned.name });
      document.body.append(link); link.click(); link.remove();
      toast(t('osint.bereinigteKopieErstellt', { name: cleaned.name }));
    } catch (error) { toast(error.message, 'error'); }
  }

  async function repeat() {
    try {
      const created = await post('/osint/cases', { kind: data.kind, target: data.target, purpose: data.purpose, note: data.purpose_note, options: data.options || {} });
      navigate(`#/recherche/${created.id}`);
    } catch (error) { toast(error.message, 'error'); }
  }

  async function pickCompany(candidate) {
    try {
      const created = await post('/osint/cases', { kind: 'company', target: candidate.name, purpose: data.purpose, note: data.purpose_note,
        options: { ...(data.options || {}), register_id: candidate.id } });
      navigate(`#/recherche/${created.id}`);
    } catch (error) { toast(error.message, 'error'); }
  }

  /** Folgeprüfung zu einer Spur: Firmen und Domains sofort, Personen über das Formular (Anlass und Bestätigung). */
  async function startLead(lead, button) {
    if (lead.kind === 'personcheck') {
      const params = new URLSearchParams({ art: 'personcheck', name: lead.target });
      if (lead.company) params.set('firma', lead.company);
      navigate(`#/recherche?${params}`);
      return;
    }
    button.disabled = true;
    const purpose = PURPOSE_BY_KIND[lead.kind]?.includes(data.purpose) ? data.purpose : 'sonstiges';
    try {
      const created = await post('/osint/cases', { kind: lead.kind, target: lead.target, purpose,
        note: t('osint.leadNote', { target: data.target, reason: lead.reason }).slice(0, 480),
        options: { ...(lead.register_id ? { register_id: lead.register_id } : {}), parent: data.id, parent_target: data.target } });
      navigate(`#/recherche/${created.id}`);
    } catch (error) { toast(error.message, 'error'); button.disabled = false; }
  }

  const sourcesPanel = (result) => h('section', { class: 'panel glass' }, h('h3', {}, icon('book', 17), t('osint.quellen', { count: (result.sources || []).length })),
    h('ol', { class: 'source-list' }, (result.sources || []).map((source) => h('li', { id: `quelle-${source.n}` },
      h('span', { class: 'source-n' }, source.n),
      h('span', {}, h('a', { href: source.url, target: '_blank', rel: 'noopener noreferrer' }, source.title),
        h('small', { class: 'muted block' }, t('osint.abgerufen', { source_name: source.source_name, retrieved_at: dateTime(source.retrieved_at) })))))));
  const logPanel = () => h('details', { class: 'panel glass log-panel', onToggle: async (event) => {
    const box = event.currentTarget.querySelector('.log-box');
    if (!event.currentTarget.open || box.dataset.loaded) return;
    const rows = await get(`/osint/cases/${caseId}/requests`);
    box.dataset.loaded = '1';
    clear(box, rows.length ? h('ul', { class: 'log-list' }, rows.map((row) => h('li', {}, h('span', { class: 'tag' }, row.source),
      h('span', { class: 'url-cell', title: row.url }, row.url),
      row.cached ? h('span', { class: 'badge' }, t('osint.cache')) : h('span', { class: `badge ${row.status && row.status < 400 ? 'ok' : 'failed'}` }, row.status || t('osint.fehler'))))) : h('p', { class: 'muted small' }, t('osint.keineAusgehendenAnfragenLokale')));
  } }, h('summary', {}, icon('list', 16), t('osint.anfrageprotokollDieserRecherche')), h('div', { class: 'log-box' }, h('span', { class: 'spinner' })));

  function draw() {
    const result = data.result || {};
    const running = data.status === 'laeuft';
    const interim = running && data.kind === 'personcheck' && result.phase === 'schnell';
    const head = h('header', { class: 'case-head' },
      h('a', { class: 'back', href: '#/recherche' }, icon('chevron', 14), t('osint.alleRecherchen')),
      h('div', { class: 'case-title' },
        h('span', { class: 'kb-icon' }, icon(KIND_ICON[data.kind], 20)),
        h('div', {}, h('h1', {}, data.target),
          h('p', { class: 'muted small' }, t('osint.wirdAmGeloescht', { kind_label: kindName(data.kind, data.kind_label), purpose_label: purposeName(data.purpose, data.purpose_label), v3: data.purpose_note ? ` (${data.purpose_note})` : '', v4: data.user_name || '', created_at: dateTime(data.created_at), v6: new Date(data.expires_at * 1000).toLocaleDateString(locale()) }))),
        h('div', { class: 'row actions' },
          !running && data.kind !== 'file' ? h('button', { class: 'btn', type: 'button', onClick: repeat, title: t('osint.mitDenselbenAngabenNeu') }, icon('refresh', 15), t('osint.erneutPruefen')) : null,
          !running && data.kind === 'file' && result.sections?.file?.cleanable !== false ? h('button', { class: 'btn', type: 'button', onClick: cleanCopy }, icon('download', 15), t('osint.bereinigteKopie')) : null,
          !running && data.kind !== 'personcheck' ? h('button', { class: 'btn', type: 'button', onClick: () => addToDossier(data) }, icon('folder', 15), t('osint.zurAkte')) : null,
          !running ? h('button', { class: 'btn primary', type: 'button', onClick: pdf }, icon('download', 15), t('osint.pdfBericht')) : null,
          h('button', {
            class: 'icon-btn', type: 'button', title: t('osint.rechercheLoeschen'),
            onClick: async () => {
              if (!await confirmDialog(t('osint.rechercheLoeschen2'), t('osint.dieErgebnisseWerdenGeloescht'))) return;
              await del(`/osint/cases/${caseId}`); toast(t('osint.rechercheGeloescht')); navigate('#/recherche');
            },
          }, icon('trash', 16)))));

    if (data.kind === 'personcheck' && result.sections?.person && (!running || interim)) {
      deepEl?.update(data);
      const body = personView(data, { onCite: showSource, sources: sourcesPanel(result), log: logPanel(),
        scout: scoutPanel(result.sections?.scout, showSource), live: scoutLive(data.progress),
        linked: linkedPanel(data.linked, data.kind), leads: leadsPanel(result.sections.person.leads, data.linked, startLead) });
      clear(page, head, ...body.slice(0, 6), deepEl, ...body.slice(6));  // nach der Kandidaten-Akte
      jumpNav(page);
      return;
    }
    if (running && data.kind === 'personcheck') {
      deepEl?.update(data);
      clear(page, head, personProgress(data), deepEl);
      return;
    }
    if (running) {
      const steps = data.progress?.steps || [];
      deepEl?.update(data);
      clear(page, head, h('section', { class: 'panel glass progress-panel' },
        h('div', { class: 'radar-anim', 'aria-hidden': 'true' }, h('i'), h('i'), h('i')),
        h('div', {}, h('h2', {}, t('osint.gisFragtOeffentlicheQuellen')),
          h('ul', { class: 'progress-steps' }, steps.map((step) => h('li', { class: step.state === 'fertig' ? 'done' : '' },
            step.state === 'fertig' ? icon('check', 15) : h('span', { class: 'spinner' }), step.label))),
          scoutLive(data.progress))), deepEl);
      return;
    }
    deepEl?.update(data);
    const findings = result.findings || [];
    const counts = result.counts || {};
    const bad = findings.filter((f) => f.severity !== 'ok');
    const good = findings.filter((f) => f.severity === 'ok');
    const graph = graphSvg(result.graph || {});
    const top = [...bad].filter((f) => f.severity === 'hoch' || f.severity === 'mittel').sort((a, b) => SEV_RANK[a.severity] - SEV_RANK[b.severity]).slice(0, 3);
    const charts = result.charts || [];
    const finance = charts.filter((c) => c.key !== 'zeitreihe');
    const series = charts.filter((c) => c.key === 'zeitreihe');
    clear(page, head,
      result.errors?.length ? h('div', { class: 'callout glass warn' }, icon('alert', 17), h('span', {}, h('strong', {}, t('osint.nichtAlleQuellenHaben')), result.errors.map((e) => `${e.source_name}: ${e.message}`).join(' · '))) : null,
      h('section', { class: `panel glass summary risk-${result.risk}` },
        scoreRing(result.score ?? 0, result.risk),
        h('div', { class: 'summary-text' },
          h('h2', {}, RISK_LABEL[result.risk] || t('osint.ergebnis')),
          h('div', { class: 'sev-counts' }, ['hoch', 'mittel', 'niedrig', 'info'].map((sev) => counts[sev] ? h('span', { class: `sev sev-${sev}` }, `${counts[sev]} ${SEVERITY[sev].toLowerCase()}`) : null),
            good.length ? h('span', { class: 'sev sev-ok' }, t('osint.inOrdnung2', { goodCount: good.length })) : null),
          top.length ? h('ul', { class: 'top-findings', 'aria-label': t('osint.dasWichtigste') }, top.map((f) => h('li', {}, h('span', { class: `sev sev-${f.severity}` }, SEVERITY[f.severity]), h('span', {}, f.title)))) : null,
          h('p', { class: 'muted small' }, t('osint.anfragenAnQuellenIn', { v1: result.request_count ?? 0, size: new Set((result.sources || []).map((s) => s.source)).size, duration: duration(result.duration_ms), count: (result.sources || []).length }))),
        result.facts?.length ? h('dl', { class: 'facts case-facts' }, result.facts.slice(0, 12).map((fact) => [h('dt', {}, fact.label),
          h('dd', {}, String(fact.value), fact.source ? cites([fact.source], showSource) : null)])) : null),
      deepEl,
      linkedPanel(data.linked, data.kind),
      leadsPanel([...(result.sections?.dig?.leads || []), ...(result.sections?.trails?.leads || [])], data.linked, startLead),
      sitePanel(result.sections?.site, result.sections?.register?.name || data.target, caseId, result.sections?.siteview, showSource),
      scoutPanel(result.sections?.scout, showSource),
      trailsPanel(result.sections?.trails, showSource),
      digPanel(result.sections?.dig, showSource),
      aiPanel(result.sections?.ai),
      imagesPanel(result.sections?.images),
      finance.length ? financePanel(finance, result.sections?.register) : null,
      h('div', { class: 'case-grid' },
        h('div', { class: 'case-col' },
          h('section', { class: 'panel glass' }, h('h3', {}, icon('alert', 17), t('osint.befunde', { badCount: bad.length })),
            bad.length ? h('ol', { class: 'findings' }, bad.map((f) => h('li', { class: `finding sev-${f.severity}` },
              h('div', { class: 'finding-head' }, h('span', { class: `sev sev-${f.severity}` }, SEVERITY[f.severity]), h('span', { class: 'tag' }, f.area), h('strong', {}, f.title), cites(f.sources, showSource)),
              f.detail ? h('p', {}, f.detail) : null,
              f.advice ? h('p', { class: 'advice' }, icon('bolt', 13), f.advice) : null)))
              : h('p', { class: 'ok-line' }, icon('check', 15), t('osint.keineAuffaelligkeiten')),
            good.length ? h('details', { class: 'good' }, h('summary', {}, t('osint.pruefungenOhneBefund', { goodCount: good.length })), h('ul', { class: 'plain' }, good.map((f) => h('li', {}, icon('check', 13), h('strong', {}, f.title), f.detail ? ` – ${f.detail}` : '', cites(f.sources, showSource))))) : null),
          ...sectionPanels({ ...result, onPick: pickCompany }, showSource)),
        h('div', { class: 'case-col' },
          graph ? h('section', { class: 'panel glass' }, h('h3', {}, icon('network', 17), t('osint.zusammenhaenge')), graph) : null,
          series.map((chart) => h('section', { class: 'panel glass' }, chartCard(chart))),
          sourcesPanel(result),
          logPanel())));
    jumpNav(page);
  }

  draw();
  const busy = () => data.status === 'laeuft' || (data.linked || []).some((item) => item.running);
  if (busy()) {
    const signature = () => JSON.stringify([data.status, data.progress, data.result?.phase, (data.linked || []).map((item) => [item.id, item.status])]);
    let last = signature();
    const tick = async () => {
      if (!page.isConnected) { clearInterval(timer); return; }
      try { data = await get(`/osint/cases/${caseId}`); } catch { clearInterval(timer); return; }
      if (!busy()) clearInterval(timer);
      const now = signature();
      if (now === last) return;
      last = now;
      whenDropdownsClosed(draw);
    };
    timer = setInterval(() => whenDropdownsClosed(tick), 700);
  }
  return () => { clearInterval(timer); deepEl?.stop(); };
}

// --- Recherche-Akten ---------------------------------------------------------------------------
const ITEM_ICON = { recherche: 'radar', notiz: 'notes', link: 'external', datei: 'clip' };
const FILE_ACCEPT = 'image/*,video/*,audio/*,.heic,.heif,.hif,.avif,.dng,.cr2,.cr3,.nef,.arw,.orf,.rw2,.raf,.pef,.srw,.svg,.mov,.mp4,.m4v,.mkv,.webm,.avi,.wmv,.flv,.mpg,.mpeg,.mts,.m2ts,.3gp,.mp3,.m4a,.wav,.flac,.ogg,.opus,.pdf,.docx,.xlsx,.pptx,.docm,.xlsm';
const mapLink = (gps) => h('a', { href: `https://www.openstreetmap.org/?mlat=${gps.lat}&mlon=${gps.lon}#map=16/${gps.lat}/${gps.lon}`, target: '_blank', rel: 'noopener noreferrer' }, icon('external', 12), t('osint.karte2'));

async function uploadToDossier(dossierId, files, note = '') {
  const form = new FormData();
  [...files].forEach((file) => form.append('files', file, file.name));
  if (note) form.append('note', note);
  const result = await api(`/osint/dossiers/${dossierId}/files`, { method: 'POST', form });
  result.errors?.forEach((e) => toast(`${e.name}: ${e.error}`, 'error'));
  return result;
}

function fileBody(item) {
  const info = item.data || {};
  const meta = info.meta || {};
  const fields = Object.entries(meta.fields || {}).filter(([k]) => ![t('osint.format'), t('osint.dateigroesse')].includes(k)).slice(0, 8);
  const media = info.media === 'video' && /^video\/(mp4|quicktime|webm|ogg)$/.test(info.mime || '')
    ? h('video', { class: 'item-media', src: item.file_url, controls: true, preload: 'metadata', playsinline: true })
    : info.media === 'audio' ? h('audio', { class: 'item-audio', src: item.file_url, controls: true, preload: 'none' })
      : item.preview_url ? h('a', { href: item.file_url, target: '_blank', rel: 'noopener', class: 'item-thumb' }, h('img', { src: item.preview_url, alt: item.title, loading: 'lazy' }))
        : null;
  return [
    media,
    h('p', { class: 'file-line small' }, icon('file', 13), ` ${info.name} · ${bytes(info.size || 0)}${meta.type ? ` · ${meta.type}` : ''} `,
      h('a', { href: `${item.file_url}?download=1`, download: info.name }, icon('download', 12), t('osint.herunterladen'))),
    item.content ? h('div', { class: 'md', html: markdown(item.content) }) : null,
    meta.gps ? h('p', { class: 'form-error small' }, icon('alert', 13), t('osint.aufnahmeort', { lat: meta.gps.lat, lon: meta.gps.lon }), mapLink(meta.gps)) : null,
    fields.length ? h('dl', { class: 'facts wide small' }, fields.map(([k, v]) => [h('dt', {}, k), h('dd', {}, v)])) : null,
    info.text ? h('details', { class: 'file-text' }, h('summary', {}, t('osint.ausgelesenerTextZeichen', { v1: (info.text_chars || info.text.length).toLocaleString(locale()) })),
      h('pre', {}, info.text.slice(0, 4000))) : null,
  ];
}
const QUESTIONS = lazy(() => [t('osint.fasseDieAkteIn'), t('osint.welcheRisikenSindOffen'),
  t('osint.wasSprichtFuerWas'), t('osint.wasFehltNochFuer')]);

async function newDossierDialog(defaults = {}) {
  const title = h('input', { type: 'text', maxlength: 120, value: defaults.title || '', placeholder: t('osint.zBLieferantenfreigabePolarstern') });
  const description = h('textarea', { rows: 3, maxlength: 2000, placeholder: t('osint.worumGehtEsWelche') });
  return new Promise((resolve) => {
    let done = false;
    modal({
      title: t('osint.neueRechercheAkte'),
      body: h('div', { class: 'form' }, field(t('osint.titel'), title), field(t('osint.beschreibungOptional'), description),
        h('p', { class: 'note' }, icon('lock', 14), t('osint.nurSieUndAdministratoren', { dossier_retention_days: meta.dossier_retention_days }))),
      onClose: () => { if (!done) resolve(null); },
      actions: [{ label: t('common.cancel') }, {
        label: t('osint.anlegen'), kind: 'primary',
        run: async () => {
          const created = await post('/osint/dossiers', { title: title.value, description: description.value, case_id: defaults.case_id || null });
          done = true; resolve(created);
        },
      }],
    });
  });
}

async function addToDossier(caseData) {
  const dossiers = await get('/osint/dossiers');
  if (!dossiers.length) {
    const created = await newDossierDialog({ title: caseData.target, case_id: caseData.id });
    if (created) { toast(t('osint.akteAngelegt', { title: created.title })); navigate(`#/recherche/akte/${created.id}`); }
    return;
  }
  let chosen = dossiers[0].id;
  const canFile = caseData.kind === 'file' && window.__aegisLastFile?.name === caseData.target;
  const fileBox = canFile ? h('input', { type: 'checkbox', checked: true }) : null;
  const list = h('div', { class: 'pick-list' }, dossiers.map((d, i) => h('label', { class: 'pick' },
    h('input', { type: 'radio', name: 'akte', value: d.id, checked: i === 0, onChange: () => { chosen = d.id; } }),
    h('span', {}, h('strong', {}, d.title), h('small', { class: 'muted block' }, t('osint.eintraegeGeaendert', { item_count: d.item_count, updated_at: relTime(d.updated_at) }))))));
  modal({
    title: t('osint.zurAkteHinzufuegen', { target: caseData.target }),
    body: h('div', { class: 'form' }, list,
      fileBox ? h('label', { class: 'check-row' }, fileBox, h('span', {}, h('strong', {}, t('osint.dateiSelbstMitAblegen')), h('small', {}, t('osint.dieDateiWirdVerschluesselt')))) : null,
      h('button', {
        class: 'link', type: 'button',
        onClick: async (event) => {
          event.currentTarget.closest('.overlay').remove();
          const created = await newDossierDialog({ title: caseData.target, case_id: caseData.id });
          if (created) { toast(t('osint.akteAngelegt', { title: created.title })); navigate(`#/recherche/akte/${created.id}`); }
        },
      }, icon('plus', 14), t('osint.neueAkteAnlegen'))),
    actions: [{ label: t('common.cancel') }, {
      label: t('osint.hinzufuegen'), kind: 'primary',
      run: async () => {
        await post(`/osint/dossiers/${chosen}/items`, { kind: 'recherche', case_id: caseData.id });
        const target = dossiers.find((d) => d.id === chosen);
        const file = window.__aegisLastFile;
        if (caseData.kind === 'file' && file && file.name === caseData.target && fileBox?.checked) await uploadToDossier(chosen, [file]);
        toast(t('osint.zurAkteHinzugefuegt', { title: target.title }));
      },
    }],
  });
}

async function drawDossierList(box) {
  const dossiers = await get('/osint/dossiers');
  const create = async () => {
    const created = await newDossierDialog();
    if (created) navigate(`#/recherche/akte/${created.id}`);
  };
  clear(box,
    h('div', { class: 'row list-head' },
      h('p', { class: 'muted small grow' }, t('osint.eineAkteSammeltRecherchen')),
      h('button', { class: 'btn primary', type: 'button', onClick: create }, icon('plus', 15), t('osint.neueAkte'))),
    dossiers.length ? h('div', { class: 'card-grid dossiers' }, dossiers.map((d) => h('a', { class: 'card glass dossier-card', href: `#/recherche/akte/${d.id}` },
      h('div', { class: 'dossier-card-head' }, h('span', { class: 'kb-icon' }, icon('folder', 20)), d.risk ? riskBadge(d.risk, null) : null),
      h('h3', {}, d.title),
      d.description ? h('p', { class: 'muted clamp' }, d.description) : null,
      h('p', { class: 'muted small' }, t('osint.recherchenEintraege', { case_count: d.case_count, item_count: d.item_count, updated_at: relTime(d.updated_at), v4: state.user.role === 'admin' && d.user_id !== state.user.id ? ` · ${d.user_name}` : '' })))))
      : h('div', { class: 'empty glass' }, icon('folder', 28), h('h2', {}, t('osint.nochKeineAkte')),
        h('p', { class: 'muted' }, t('osint.legenSieEineAkte')),
        h('button', { class: 'btn primary', type: 'button', onClick: create }, icon('plus', 15), t('osint.neueAkte'))));
}

function snapshotBody(item) {
  const d = item.data || {};
  if (d.person?.length) return personSnapshot(item);
  return [
    h('div', { class: 'snap-head' }, d.risk ? riskBadge(d.risk, d.score) : null, h('span', { class: 'muted small' }, t('osint.rechercheVom', { v1: d.purpose_label || '', case_created_at: dateTime(d.case_created_at) }))),
    d.facts?.length ? h('dl', { class: 'facts wide' }, d.facts.slice(0, 8).map((f) => [h('dt', {}, f.label), h('dd', {}, String(f.value))])) : null,
    d.findings?.length ? h('ul', { class: 'snap-findings' }, d.findings.slice(0, 8).map((f) => h('li', {}, h('span', { class: `sev sev-${f.severity}` }, SEVERITY[f.severity]), h('span', {}, f.title))))
      : h('p', { class: 'ok-line' }, icon('check', 15), t('osint.keineAuffaelligkeiten')),
    d.charts?.length ? (() => {
      const { tabs, holder } = chartTabs(d.charts);
      return h('details', { class: 'snap-charts', open: true }, h('summary', {}, icon('chart', 14), t('osint.finanzentwicklungBundesanzeiger')), tabs, holder);
    })() : null,
    h('p', { class: 'small' }, item.case_available ? h('a', { href: `#/recherche/${item.case_id}` }, icon('external', 13), t('osint.vollstaendigerBerichtMitAllen'))
      : h('span', { class: 'muted' }, t('osint.derVollstaendigeBerichtWurde'))),
  ];
}

async function renderDossier(main, dossierId) {
  const page = h('div', { class: 'page wide osint dossier' });
  clear(main, page);
  let data = await get(`/osint/dossiers/${dossierId}`);
  let mode = 'notiz';

  async function reload() { data = await get(`/osint/dossiers/${dossierId}`); draw(); }

  async function ask(text) {
    const question = (text || '').trim();
    if (!question) return;
    const conv = await post(`/osint/dossiers/${dossierId}/chat`);
    try { sessionStorage.setItem('aegis-pending-prompt', JSON.stringify({ conversation: conv.id, text: question })); } catch { /* ohne Speicher: Frage erneut eingeben */ }
    navigate(`#/chat/${conv.id}`);
  }

  async function editItem(item) {
    const titleInput = h('input', { type: 'text', value: item.title, maxlength: 200 });
    const content = h('textarea', { rows: 8 }, item.content);
    const url = h('input', { type: 'url', value: item.url });
    modal({
      title: { link: t('osint.linkBearbeiten'), datei: t('osint.dateiEintragBearbeiten') }[item.kind] || t('osint.notizBearbeiten'), wide: true,
      body: h('div', { class: 'form' }, field(t('osint.titel'), titleInput), item.kind === 'link' ? field(t('osint.adresse'), url) : null,
        field(item.kind === 'notiz' ? t('osint.textMarkdown') : t('osint.notiz'), content)),
      actions: [{ label: t('common.cancel') }, {
        label: t('common.save'), kind: 'primary',
        run: async () => { await api(`/osint/dossiers/${dossierId}/items/${item.id}`, { method: 'PATCH', body: { title: titleInput.value, content: content.value, url: url.value } }); await reload(); },
      }],
    });
  }

  function itemCard(item) {
    const fromAi = item.author === 'ki';
    const sources = item.kind !== 'recherche' ? item.data?.sources || [] : [];
    return h('li', { class: `dossier-item kind-${item.kind} ${fromAi ? 'by-ai' : ''}`, id: `eintrag-${item.id}` },
      h('span', { class: 'item-dot' }, icon(ITEM_ICON[item.kind] || 'notes', 15)),
      h('article', { class: 'panel glass' },
        h('header', { class: 'item-head' },
          h('div', { class: 'grow' }, h('strong', {}, item.title || item.kind_label),
            h('small', { class: 'muted block' }, `${item.kind_label} · ${fromAi ? t('osint.ergaenztVonGis') : item.user_name || t('osint.sieText')} · ${dateTime(item.created_at)}${item.updated_at - item.created_at > 5 ? t('osint.bearbeitet') : ''}`)),
          fromAi ? h('span', { class: 'badge ai' }, icon('spark', 12), t('osint.gis')) : null,
          item.kind !== 'recherche' ? h('button', { class: 'icon-btn', type: 'button', title: t('osint.bearbeiten'), onClick: () => editItem(item) }, icon('edit', 14)) : null,
          h('button', {
            class: 'icon-btn', type: 'button', title: t('osint.ausDerAkteEntfernen'),
            onClick: async () => {
              if (!await confirmDialog(t('osint.eintragEntfernen'), t('osint.wirdAusDerAkte', { v1: item.title || item.kind_label }), t('osint.entfernen'))) return;
              await del(`/osint/dossiers/${dossierId}/items/${item.id}`); await reload();
            },
          }, icon('trash', 14))),
        item.kind === 'recherche' ? snapshotBody(item)
          : item.kind === 'datei' ? fileBody(item)
          : item.kind === 'link' ? [h('p', {}, h('a', { href: item.url, target: '_blank', rel: 'noopener noreferrer' }, icon('external', 13), ` ${item.url}`)), item.content ? h('div', { class: 'md', html: markdown(item.content) }) : null]
            : h('div', { class: 'md', html: markdown(item.content) }),
        sources.length ? h('p', { class: 'item-sources small' }, icon('book', 13), t('osint.quellen2'), sources.map((src, i) => [i ? ' · ' : '', h('a', { href: src.url, target: '_blank', rel: 'noopener noreferrer' }, src.title || src.url)])) : null));
  }

  async function composer() {
    const box = h('div', { class: 'form' });
    const save = h('button', { class: 'btn primary', type: 'submit' }, icon('plus', 15), t('osint.zurAkteHinzufuegen2'));
    const titleInput = h('input', { type: 'text', maxlength: 200, placeholder: t('osint.ueberschriftOptional') });
    const text = h('textarea', { rows: 4, placeholder: t('osint.wasHabenSieHerausgefunden') });
    const url = h('input', { type: 'url', placeholder: 'https://…' });
    const caseSelect = h('select', {});
    let cases = [];
    let picked = [];
    const pickInput = h('input', { type: 'file', multiple: true, hidden: true, accept: FILE_ACCEPT, onChange: () => { addPicked([...pickInput.files]); pickInput.value = ''; } });
    const pickedList = h('ul', { class: 'picked-files' });
    function addPicked(files) {
      picked = [...picked, ...files].slice(0, 20);
      clear(pickedList, picked.map((file, index) => h('li', {},
        file.type.startsWith('image/') && !/hei[cf]/i.test(file.type) ? h('img', { src: URL.createObjectURL(file), alt: '' }) : h('span', { class: 'file-ic' }, icon(file.type.startsWith('video/') ? 'play' : 'file', 16)),
        h('span', { class: 'grow' }, file.name, h('small', { class: 'muted block' }, bytes(file.size))),
        h('button', { class: 'icon-btn', type: 'button', title: t('osint.entfernen'), onClick: () => { picked.splice(index, 1); addPicked([]); } }, icon('x', 13)))));
      save.disabled = !picked.length;
    }
    if (mode === 'recherche') {
      const inDossier = new Set(data.items.map((i) => i.case_id).filter(Boolean));
      cases = (await get('/osint/cases')).filter((c) => c.status === 'fertig' && !inDossier.has(c.id));
      clear(caseSelect, cases.length ? cases.map((c) => h('option', { value: c.id }, `${c.target} · ${kindName(c.kind, c.kind_label)} · ${relTime(c.created_at)}`)) : h('option', { value: '' }, t('osint.keineWeitereFertigeRecherche')));
    }
    clear(box,
      mode === 'notiz' ? [field(t('osint.ueberschrift'), titleInput), field(t('osint.notiz'), text)] : null,
      mode === 'link' ? [h('div', { class: 'form-row' }, field(t('osint.adresse'), url), field(t('osint.titel'), titleInput)), field(t('osint.notizOptional'), text)] : null,
      mode === 'datei' ? [h('div', {
        class: 'dropzone glass small', tabindex: 0, role: 'button',
        onClick: () => pickInput.click(), onKeydown: (event) => { if (event.key === 'Enter') pickInput.click(); },
        onDragover: (event) => { event.preventDefault(); event.currentTarget.classList.add('over'); },
        onDragleave: (event) => event.currentTarget.classList.remove('over'),
        onDrop: (event) => { event.preventDefault(); event.currentTarget.classList.remove('over'); addPicked([...event.dataTransfer.files]); },
      }, icon('upload', 22), h('strong', {}, t('osint.fotosVideosScreenshotsOder')),
      h('span', { class: 'muted small' }, t('osint.mehrereAufEinmalAuch'))),
      pickInput, pickedList, field(t('osint.notizZuDenDateien'), text)] : null,
      mode === 'recherche' ? [field(t('osint.recherche'), caseSelect), h('p', { class: 'muted small' }, t('osint.dieAkteSpeichertEine'),
        h('a', { href: '#/recherche' }, t('osint.neueRechercheStarten')))] : null);
    save.disabled = (mode === 'recherche' && !cases.length) || mode === 'datei';
    const form = h('form', {
      class: 'panel glass add-item',
      onSubmit: async (event) => {
        event.preventDefault();
        save.disabled = true;
        try {
          if (mode === 'datei') {
            const busy = toast(t('osint.abgelegt', { v1: picked.length === 1 ? t('osint.dateiWird') : t('osint.dateienWerden', { pickedCount: picked.length }) }));
            const result = await uploadToDossier(dossierId, picked, text.value);
            busy?.remove?.();
            toast(t('osint.inDerAkteAbgelegt', { v1: result.items.length === 1 ? t('osint.datei') : t('osint.dateien', { itemsCount: result.items.length }) }));
            await reload();
            return;
          }
          await post(`/osint/dossiers/${dossierId}/items`, mode === 'recherche' ? { kind: 'recherche', case_id: caseSelect.value }
            : { kind: mode, title: titleInput.value, content: text.value, url: url.value });
          toast(t('osint.zurAkteHinzugefuegt2'));
          await reload();
        } catch (error) { toast(error.message, 'error'); save.disabled = false; }
      },
    },
    h('div', { class: 'new-case-head' }, h('h2', {}, t('osint.ergaenzen')),
      h('div', { class: 'segmented kinds', role: 'tablist' }, [['notiz', t('osint.notiz'), 'notes'], ['datei', t('osint.datei'), 'clip'], ['recherche', t('osint.recherche'), 'radar'], ['link', t('osint.link'), 'external']].map(([id, label, ic]) => h('button', {
        type: 'button', role: 'tab', class: id === mode ? 'active' : '', 'aria-selected': id === mode ? 'true' : 'false',
        onClick: async () => { mode = id; form.replaceWith(await composer()); },
      }, icon(ic, 14), label)))),
    box, h('div', { class: 'row' }, save));
    return form;
  }

  async function draw() {
    const counts = { recherche: 0, notiz: 0, link: 0, datei: 0, ki: 0 };
    data.items.forEach((item) => { counts[item.kind] += 1; if (item.author === 'ki') counts.ki += 1; });
    const question = h('textarea', { rows: 3, placeholder: t('osint.frageZurAkteStellen'),
      onKeydown: (event) => { if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); ask(question.value); } } });
    const titleEl = h('h1', {}, data.title);
    const head = h('header', { class: 'case-head' },
      h('a', { class: 'back', href: '#/recherche/akten' }, icon('chevron', 14), t('osint.alleAkten')),
      h('div', { class: 'case-title' },
        h('span', { class: 'kb-icon' }, icon('folder', 20)),
        h('div', {}, h('button', {
          class: 'title-edit', type: 'button', title: t('osint.titelAendern'),
          onClick: async () => {
            const next = await promptDialog(t('osint.akteUmbenennen'), t('osint.titel'), data.title);
            if (next) { await api(`/osint/dossiers/${dossierId}`, { method: 'PATCH', body: { title: next } }); await reload(); }
          },
        }, titleEl, icon('edit', 13)),
        h('p', { class: 'muted small' }, data.description || t('osint.keineBeschreibung'), ' · ',
          h('button', {
            class: 'link', type: 'button',
            onClick: async () => {
              const area = h('textarea', { rows: 4, maxlength: 2000 }, data.description);
              modal({ title: t('osint.beschreibung'), body: h('div', { class: 'form' }, field(t('osint.worumGehtEs'), area)),
                actions: [{ label: t('common.cancel') }, { label: t('common.save'), kind: 'primary', run: async () => { await api(`/osint/dossiers/${dossierId}`, { method: 'PATCH', body: { description: area.value } }); await reload(); } }] });
            },
          }, t('osint.editWord')))),
        h('div', { class: 'row actions' },
          h('button', {
            class: 'btn', type: 'button',
            onClick: async (event) => {
              const button = event.currentTarget; button.disabled = true;
              try {
                const file = await post(`/osint/dossiers/${dossierId}/report`);
                const link = h('a', { href: file.url, download: file.name });
                document.body.append(link); link.click(); link.remove();
                toast(t('osint.wirdHeruntergeladen', { name: file.name, bytes: bytes(file.size) }));
              } catch (error) { toast(error.message, 'error'); }
              button.disabled = false;
            },
          }, icon('download', 15), 'PDF'),
          h('button', { class: 'btn primary', type: 'button', onClick: () => ask(t('osint.fasseDenAktuellenStand')) }, icon('chat', 15), t('osint.mitGisBesprechen')),
          h('button', {
            class: 'icon-btn', type: 'button', title: t('osint.akteLoeschen'),
            onClick: async () => {
              if (!await confirmDialog(t('osint.akteLoeschen2'), t('osint.mitEintraegenWirdGeloescht', { title: data.title, item_count: data.item_count }))) return;
              await del(`/osint/dossiers/${dossierId}`); toast(t('osint.akteGeloescht')); navigate('#/recherche/akten');
            },
          }, icon('trash', 16)))));
    const items = [...data.items].reverse();
    clear(page, head,
      h('div', { class: 'case-grid dossier-grid' },
        h('div', { class: 'case-col' },
          await composer(),
          items.length ? h('ol', { class: 'dossier-items' }, items.map(itemCard))
            : h('div', { class: 'empty glass' }, icon('folder', 26), h('h2', {}, t('osint.dieAkteIstNoch')),
              h('p', { class: 'muted' }, t('osint.fuegenSieObenEine')))),
        h('div', { class: 'case-col side' },
          h('section', { class: 'panel glass ask' },
            h('h3', {}, icon('spark', 17), t('osint.gisZurAkteFragen')),
            h('p', { class: 'muted small' }, t('osint.gisKenntAlleEintraege')),
            h('div', { class: 'ask-box' }, question, h('button', { class: 'send', type: 'button', title: t('osint.fragen'), onClick: () => ask(question.value) }, icon('send', 17))),
            h('div', { class: 'suggestions' }, QUESTIONS.map((text) => h('button', { class: 'chip-btn', type: 'button', onClick: () => ask(text) }, text))),
            data.conversations?.length ? [h('h4', { class: 'sub-head' }, t('osint.bisherigeGespraeche')), h('ul', { class: 'plain convs' }, data.conversations.map((c) => h('li', {},
              h('a', { href: `#/chat/${c.id}` }, icon('chat', 13), ` ${c.title}`), h('small', { class: 'muted' }, t('osint.nachrichten', { messages: c.messages, updated_at: relTime(c.updated_at) })))))] : null),
          h('section', { class: 'panel glass' },
            h('h3', {}, icon('layers', 17), t('osint.ueberblick')),
            h('dl', { class: 'facts wide' },
              h('dt', {}, t('osint.recherchen')), h('dd', {}, String(counts.recherche)),
              h('dt', {}, t('osint.notizen')), h('dd', {}, String(counts.notiz)),
              h('dt', {}, t('osint.links')), h('dd', {}, String(counts.link)),
              h('dt', {}, t('osint.dateien2')), h('dd', {}, String(counts.datei)),
              h('dt', {}, t('osint.vonGisErgaenzt')), h('dd', {}, String(counts.ki)),
              h('dt', {}, t('osint.angelegt')), h('dd', {}, data.user_name ? t('osint.createdBy', { when: dateTime(data.created_at), name: data.user_name }) : dateTime(data.created_at)),
              h('dt', {}, t('osint.loeschung')), h('dd', {}, t('osint.amFallsBisDahin', { v1: new Date(data.expires_at * 1000).toLocaleDateString(locale()) })))))));
  }

  await draw();
  return null;
}
