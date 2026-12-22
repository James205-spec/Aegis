// OSINT – Personenprüfung: Eingabe mit Kartenvorschau, Bild-Metadaten und Prüftiefe; Personen-Akte mit Grafiken.
// Rechtsrahmen: nur verlässliche öffentliche Quellen, jede Aussage mit Quelle und Sicherheit, keine Gesichtserkennung.
// i18n: all texts from the catalog
import { api, get, post } from '../api.js';
import { navigate } from '../app.js';
import { chartCard, clear, dateTime, duration, field, h, icon, modal, toast } from '../ui.js';
import { graphSvg } from './osint.js';
import { scoutLive } from './osint-scout.js';
import { lazy, locale, t } from '../i18n.js';

const CONF_ORDER = ['amtlich', 'selbst', 'presse', 'wikidata', 'hinweis'];
const CONF_LABEL = lazy(() => ({ amtlich: t('osintperson.amtlichBelegt'), selbst: t('osintperson.selbstauskunft'), presse: t('osintperson.presse'), wikidata: t('osintperson.wikidata'), hinweis: t('osintperson.hinweisUnbestaetigt') }));
const CONF_HELP = lazy(() => ({
  amtlich: t('osintperson.handelsregisterOderAmtlicheListe'),
  selbst: t('osintperson.websiteImpressumOderUeber'),
  presse: t('osintperson.presseartikelMitVollemNamen'),
  wikidata: t('osintperson.gemeinschaftlichGepflegteDatenbank'),
  hinweis: t('osintperson.nurEinAnhaltspunktZ'),
}));
const MODE_INFO = lazy(() => ({
  schnell: { icon: 'bolt', text: t('osintperson.handelsregisterSanktionslistenWikidataPresse') },
  tief: { icon: 'radar', text: t('osintperson.zusaetzlichFirmenWebsitesImpressum') },
  beides: { icon: 'layers', text: t('osintperson.dasSchnelleErgebnisLiegt') },
}));
const RADII = [2, 5, 10, 15, 25, 50, 100];
const dateDe = (iso) => (iso ? iso.slice(0, 10).split('-').reverse().join('.') : '');
const year = (iso) => (iso ? iso.slice(0, 4) : '');
const initials = (name) => {
  const parts = String(name || '?').split(/\s+/).filter(Boolean);
  return `${parts[0]?.[0] || '?'}${parts.length > 1 ? parts[parts.length - 1][0] : ''}`.toUpperCase();
};
const km = (value) => (value === null || value === undefined ? '' : `${Math.round(value).toLocaleString(locale())} km`);

export function confBadge(conf) {
  if (!conf) return null;
  return h('span', { class: `conf conf-${conf}`, title: CONF_HELP[conf] || '' }, CONF_LABEL[conf] || conf);
}

// Words in the server's German match reasons that mark a doubt rather than a hit.
const DOUBT = /entfernt|weicht|nicht/;

function citeButtons(numbers, onCite) {
  return (numbers || []).filter(Boolean).map((n) => h('button', { type: 'button', class: 'cite', title: t('osintperson.quelle', { n }), onClick: () => onCite(n) }, String(n)));
}

function omittedModal(items) {
  modal({
    title: t('osintperson.wasGisBeiPersonen'), wide: true,
    body: h('div', { class: 'form' }, h('ul', { class: 'principles' }, (items || []).map((item) => h('li', {}, icon('lock', 15),
      h('span', {}, h('strong', {}, item.title), ' – ', item.text))))),
    actions: [{ label: t('common.close') }],
  });
}

// --- Eingabe ---------------------------------------------------------------------------------------------
/** Formular der Personenprüfung. Liefert die Elemente und eine Funktion, die die Anfrage zusammenstellt. */
export function personForm(meta, { purpose, target, company: presetCompany = '' }) {
  let place = null;
  let radius = 10;
  let image = null;
  let mode = 'beides';
  const birth = h('input', { type: 'text', placeholder: 'z. B. 1979', maxlength: 4, inputmode: 'numeric' });
  const company = h('input', { type: 'text', maxlength: 160, placeholder: t('osintperson.zBWendelmoorLandtechnik'), value: presetCompany, autocomplete: 'off' });
  const role = h('input', { type: 'text', maxlength: 160, placeholder: t('osintperson.zBBeamtinIm'), autocomplete: 'off' });
  const legitimate = h('input', { type: 'checkbox' });
  const websites = h('input', { type: 'text', maxlength: 600, placeholder: t('osintperson.zBLandfrauenTreene'), autocomplete: 'off', inputmode: 'url' });
  const note = h('input', { type: 'text', maxlength: 300, placeholder: t('osintperson.zBPachtvertragHofstelle') });
  const where = h('input', { type: 'search', placeholder: t('osintperson.ortGemeindeOderPostleitzahl'), autocomplete: 'off', enterkeyhint: 'search' });
  const findBtn = h('button', { class: 'btn', type: 'button' }, icon('search', 15), t('osintperson.ortSuchen'));
  const results = h('div', { class: 'place-results' });
  const mapBox = h('div', { class: 'map-preview' });
  const radiusOut = h('output', {}, `${radius} km`);
  const slider = h('input', { type: 'range', min: 0, max: RADII.length - 1, step: 1, value: RADII.indexOf(radius), 'aria-label': t('osintperson.umkreis') });
  const radiusRow = h('label', { class: 'radius-row', hidden: true }, h('span', {}, t('osintperson.umkreis')), slider, radiusOut);
  const fileInput = h('input', { type: 'file', class: 'person-file', accept: 'image/*,.heic,.heif', hidden: true });
  const imageBox = h('div', { class: 'ref-image' });
  const modeBox = h('div', { class: 'mode-cards', role: 'radiogroup', 'aria-label': t('osintperson.prueftiefe') });

  function drawMap() {
    if (!place) {
      clear(mapBox, h('div', { class: 'map-empty' }, icon('globe', 26), h('strong', {}, t('osintperson.ungefaehrerStandort')),
        h('span', { class: 'muted small' }, t('osintperson.ortSuchenUndAuswaehlen'))));
      radiusRow.hidden = true;
      return;
    }
    radiusRow.hidden = false;
    const img = h('img', { alt: t('osintperson.karteUmkreisKm', { label: place.label, radius }), src: `/api/osint/map.png?lat=${place.lat}&lon=${place.lon}&radius=${radius}` });
    img.addEventListener('error', () => { img.replaceWith(h('div', { class: 'map-empty' }, icon('alert', 20), h('span', { class: 'muted small' }, t('osintperson.karteNichtVerfuegbar')))); });
    clear(mapBox, img, h('div', { class: 'map-label glass' }, icon('check', 14),
      h('span', {}, h('strong', {}, place.name || place.label), h('small', { class: 'muted block' }, [place.county, place.state].filter(Boolean).join(' · ') || place.label)),
      h('button', { class: 'icon-btn', type: 'button', title: t('osintperson.standortEntfernen'), onClick: () => { place = null; where.value = ''; drawMap(); } }, icon('x', 14))),
    h('span', { class: 'map-credit' }, t('osintperson.openstreetmapMitwirkende')));
  }
  let slideTimer = 0;
  slider.addEventListener('input', () => {
    radius = RADII[Number(slider.value)];
    radiusOut.textContent = `${radius} km`;
    clearTimeout(slideTimer);
    slideTimer = setTimeout(drawMap, 250);
  });

  async function findPlaces() {
    const q = where.value.trim();
    if (q.length < 2) { toast(t('osintperson.bitteEinenOrtEingeben'), 'error'); return; }
    findBtn.disabled = true;
    clear(results, h('p', { class: 'muted small' }, h('span', { class: 'spinner' }), t('osintperson.sucheInOpenStreetMap')));
    try {
      const found = await get(`/osint/places?q=${encodeURIComponent(q)}`);
      if (!found.length) clear(results, h('p', { class: 'muted small' }, t('osintperson.keinOrtGefundenMit')));
      else if (found.length === 1) { choose(found[0]); }
      else {
        clear(results, h('ul', { class: 'candidates places' }, found.map((p) => h('li', {}, h('button', { type: 'button', class: 'candidate glass', onClick: () => choose(p) },
          icon('globe', 15), h('span', {}, h('strong', {}, p.name || p.label), h('small', { class: 'muted block' }, p.label)),
          p.kind ? h('span', { class: 'tag' }, p.kind) : null)))));
      }
    } catch (error) { clear(results); toast(error.message, 'error'); }
    findBtn.disabled = false;
  }
  function choose(p) {
    place = p;
    // Ein Ort mit großer Ausdehnung (Stadt, Landkreis) bekommt automatisch einen passenden Umkreis
    if (p.extent_km) {
      radius = RADII.find((r) => r >= Math.min(p.extent_km, 100)) || 100;
      slider.value = RADII.indexOf(radius);
      radiusOut.textContent = `${radius} km`;
    }
    where.value = p.name || p.label;
    clear(results);
    drawMap();
  }
  findBtn.addEventListener('click', findPlaces);
  where.addEventListener('keydown', (event) => { if (event.key === 'Enter') { event.preventDefault(); findPlaces(); } });

  function drawImage() {
    if (!image) {
      clear(imageBox, h('div', {
        class: 'dropzone glass small', tabindex: 0, role: 'button',
        onClick: () => fileInput.click(), onKeydown: (event) => { if (event.key === 'Enter') fileInput.click(); },
        onDragover: (event) => { event.preventDefault(); event.currentTarget.classList.add('over'); },
        onDragleave: (event) => event.currentTarget.classList.remove('over'),
        onDrop: (event) => { event.preventDefault(); event.currentTarget.classList.remove('over'); if (event.dataTransfer.files[0]) upload(event.dataTransfer.files[0]); },
      }, icon('image', 22), h('strong', {}, t('osintperson.bildHinzufuegenOptional')),
      h('span', { class: 'muted' }, t('osintperson.gisLiestNurAufnahmeort'))));
      return;
    }
    const meta = [
      image.taken ? [t('osintperson.aufgenommen'), image.taken] : null,
      image.camera ? [t('osintperson.kamera'), image.camera] : null,
      image.gps ? [t('osintperson.aufnahmeort'), `${image.gps.lat.toFixed(4)}, ${image.gps.lon.toFixed(4)}`] : [t('osintperson.aufnahmeort'), t('osintperson.nichtImBildGespeichert')],
      image.width ? [t('osintperson.groesse'), `${image.width} × ${image.height} px`] : null,
    ].filter(Boolean);
    clear(imageBox, h('div', { class: 'ref-card glass' },
      h('img', { src: image.thumb, alt: t('osintperson.referenzbild', { name: image.name }) }),
      h('div', { class: 'ref-meta' },
        h('div', { class: 'row' }, h('strong', { class: 'grow' }, image.name),
          h('button', { class: 'icon-btn', type: 'button', title: t('osintperson.bildEntfernen'), onClick: () => { image = null; drawImage(); } }, icon('x', 14))),
        h('dl', { class: 'facts wide' }, meta.map(([k, v]) => [h('dt', {}, k), h('dd', {}, v)])),
        image.gps && !place ? h('button', {
          class: 'btn small', type: 'button',
          onClick: () => choose({ lat: image.gps.lat, lon: image.gps.lon, name: t('osintperson.photoLocation'), label: t('osintperson.aufnahmeortDesBildesGPS'), extent_km: 5 }),
        }, icon('globe', 14), t('osintperson.aufnahmeortAlsStandort')) : null,
        h('p', { class: 'muted small' }, t('osintperson.vorschauOhneMetadatenDas')))));
  }
  async function upload(file) {
    const form = new FormData();
    form.append('file', file);
    clear(imageBox, h('div', { class: 'dropzone glass small' }, h('span', { class: 'spinner' }), h('span', { class: 'muted' }, t('osintperson.wirdGelesen', { name: file.name }))));
    try {
      image = await api('/osint/person-image', { method: 'POST', form });
    } catch (error) { image = null; toast(error.message, 'error'); }
    drawImage();
  }
  fileInput.addEventListener('change', () => { if (fileInput.files[0]) upload(fileInput.files[0]); fileInput.value = ''; });

  function drawModes() {
    clear(modeBox, Object.entries(meta.person_modes || {}).map(([id, label]) => h('button', {
      type: 'button', role: 'radio', class: `mode-card glass${id === mode ? ' active' : ''}`, 'aria-checked': String(id === mode),
      onClick: () => { mode = id; drawModes(); },
    }, h('span', { class: 'mode-icon' }, icon(MODE_INFO[id]?.icon || 'radar', 18)), h('strong', {}, label), h('span', { class: 'muted small' }, MODE_INFO[id]?.text || ''))));
  }

  drawMap();
  drawImage();
  drawModes();

  const body = [
    h('div', { class: 'form-row person-name' },
      field(t('osintperson.firmaDerPersonOptional'), company, t('osintperson.wennBekanntGisSucht')),
      field(t('osintperson.geburtsjahrOptional'), birth, t('osintperson.hilftBeiGleichnamigenPersonen'))),
    field(t('osintperson.berufOderBehoerdeOptional'), role,
      t('osintperson.lenktDenKIErmittler')),
    field(t('osintperson.websitesAufDenenDie'), websites,
      t('osintperson.firmenVereinsOderGemeindeseiten')),
    h('div', { class: 'person-inputs' },
      h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('osintperson.ungefaehrerStandort')),
        h('div', { class: 'input-row' }, where, findBtn), results, mapBox, radiusRow),
      h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('osintperson.bild')), imageBox, fileInput)),
    h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('osintperson.prueftiefe')), modeBox),
    h('div', { class: 'form-row' }, field(t('osintperson.zweck'), purpose, t('osintperson.wirdMitIhremNamen')), field(t('osintperson.anlassPflicht'), note, t('osintperson.konkreterAnlassDerPruefung'))),
    h('label', { class: 'check-row' }, legitimate, h('span', {}, h('strong', {}, t('osintperson.berechtigtesInteresseBestaetigen')),
      h('small', {}, t('osintperson.diePruefungDientDem')))),
    h('p', { class: 'note' }, icon('lock', 14), h('span', {}, t('osintperson.ohneOrtUndBild'),
      h('button', { class: 'link', type: 'button', onClick: () => omittedModal(meta.person_omitted) }, t('osintperson.wasGisBewusstNicht')))),
  ];

  function collect() {
    const options = { mode, legitimate: legitimate.checked };
    if (place) options.location = { ...place, radius_km: radius };
    if (image) options.image_token = image.token;
    if (birth.value.trim()) options.birth_year = birth.value.trim();
    if (company.value.trim().length >= 3) options.company = company.value.trim();
    if (role.value.trim()) options.role = role.value.trim();
    const sites = websites.value.split(/[\s,;]+/).map((x) => x.trim()).filter(Boolean);
    if (sites.length) options.websites = sites.slice(0, 8);
    if (!legitimate.checked) throw new Error(t('osintperson.bitteDasBerechtigteInteresse'));
    if (note.value.trim().length < 10) throw new Error(t('osintperson.bitteDenAnlassDer'));
    return { kind: 'personcheck', target: target.value.trim(), purpose: purpose.value, note: note.value.trim(), options };
  }
  return { body, collect };
}

// --- Personen-Akte -------------------------------------------------------------------------------------
function matchRing(value, size = 64) {
  const r = size / 2 - 6;
  const length = 2 * Math.PI * r;
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', `0 0 ${size} ${size}`);
  svg.setAttribute('class', `match-ring ${value >= 75 ? 'high' : value >= 50 ? 'mid' : 'low'}`);
  svg.setAttribute('role', 'img');
  svg.setAttribute('aria-label', t('osintperson.uebereinstimmungProzent', { value }));
  svg.innerHTML = `<circle class="track" cx="${size / 2}" cy="${size / 2}" r="${r}"/><circle class="value" cx="${size / 2}" cy="${size / 2}" r="${r}" stroke-dasharray="${(value / 100) * length} ${length}" transform="rotate(-90 ${size / 2} ${size / 2})"/>`
    + `<text x="${size / 2}" y="${size / 2 + 5}" text-anchor="middle">${value}%</text>`;
  return svg;
}

/** Sicherheit der Aussagen als gestapelter Balken – mit Zahlen, nicht nur Farbe. */
function confidenceBar(counts) {
  const total = CONF_ORDER.reduce((sum, k) => sum + (counts?.[k] || 0), 0);
  if (!total) return null;
  return h('div', { class: 'conf-bar-wrap' },
    h('div', { class: 'conf-bar', role: 'img', 'aria-label': CONF_ORDER.map((k) => `${CONF_LABEL[k]}: ${counts[k] || 0}`).join(', ') },
      CONF_ORDER.filter((k) => counts[k]).map((k) => h('i', { class: `conf-${k}`, style: { flex: String(counts[k]) }, title: `${CONF_LABEL[k]}: ${counts[k]}` }))),
    h('div', { class: 'conf-legend' }, CONF_ORDER.filter((k) => counts[k]).map((k) => h('span', {}, h('i', { class: `conf-${k}` }), `${CONF_LABEL[k]} `, h('b', {}, counts[k])))));
}

/** Zeitstrahl der Funktionen und Beteiligungen laut Handelsregister. */
function timelinePanel(items) {
  const rows = (items || []).filter((item) => item.start);
  if (!rows.length) return null;
  const now = new Date().getFullYear() + 1;
  const first = Math.min(...rows.map((r) => Number(year(r.start))));
  const from = Math.max(first - 1, now - 40);
  const span = Math.max(now - from, 4);
  const pos = (iso, fallback) => {
    if (!iso) return fallback;
    const d = new Date(iso);
    return Math.min(Math.max(((d.getFullYear() + d.getMonth() / 12) - from) / span, 0), 1) * 100;
  };
  const step = span > 24 ? 10 : span > 10 ? 5 : 2;
  const ticks = [];
  for (let y = Math.ceil(from / step) * step; y <= now; y += step) ticks.push(y);
  return h('section', { class: 'panel glass' },
    h('h3', {}, icon('clock', 17), t('osintperson.zeitstrahlLautHandelsregister')),
    h('div', { class: 'timeline' },
      h('div', { class: 'tl-axis' }, ticks.map((y) => h('span', { style: { left: `${((y - from) / span) * 100}%` } }, String(y)))),
      rows.map((row) => {
        const left = pos(row.start, 0);
        const right = row.end ? pos(row.end, 100) : 100;
        const open = !row.end;
        return h('div', { class: 'tl-row' },
          h('div', { class: 'tl-label' }, h('strong', {}, row.label), h('small', { class: 'muted block' }, `${row.role} · ${year(row.start)}–${row.end ? year(row.end) : t('osintperson.today')}`)),
          h('div', { class: 'tl-track' }, h('div', {
            class: `tl-bar ${row.kind}${open ? ' open' : ''}`, style: { left: `${left}%`, width: `${Math.max(right - left, 1.2)}%` },
            title: t('osintperson.bis', { label: row.label, role: row.role, dateDe: dateDe(row.start), v4: row.end ? dateDe(row.end) : t('osintperson.today') }),
          })));
      })),
    h('div', { class: 'legend' }, h('span', { style: { '--node': 'var(--series-1)' } }, h('i'), t('osintperson.funktionZBGeschaeftsfuehrung')),
      h('span', { style: { '--node': 'var(--series-3)' } }, h('i'), t('osintperson.beteiligung')), h('span', {}, t('osintperson.laeuftNoch'))));
}

function relationsList(relations, onCite) {
  if (!relations?.length) return h('p', { class: 'muted small' }, t('osintperson.keineBelegtenVerbindungenGefunden'));
  const groups = [
    [t('osintperson.familieAusdruecklichGenannt'), relations.filter((r) => r.quote && r.confidence !== 'hinweis' && ![t('osintperson.geschaeftlichVerbunden'), t('osintperson.aufDerWebsiteGenannt')].includes(r.relation))],
    [t('osintperson.geschaeftlich'), relations.filter((r) => !r.quote && r.confidence !== 'hinweis')],
    [t('osintperson.hinweiseUnbestaetigt'), relations.filter((r) => r.confidence === 'hinweis')],
  ];
  return groups.filter(([, list]) => list.length).map(([title, list]) => [h('h4', { class: 'sub-head' }, title), h('ul', { class: 'relations' }, list.map((r) => h('li', { class: `relation conf-edge-${r.confidence}` },
    h('div', { class: 'row' }, h('span', { class: 'rel-avatar' }, initials(r.name)), h('span', { class: 'grow' }, h('strong', {}, r.name), h('small', { class: 'muted block' }, r.relation)),
      confBadge(r.confidence), citeButtons([r.source], onCite)),
    r.quote ? h('blockquote', {}, `„${r.quote}“`) : null,
    h('p', { class: 'muted small' }, r.basis))))]);
}

function familyBox(family, onCite) {
  if (family?.status) {
    return h('div', { class: 'family-box documented' }, h('span', { class: 'family-icon' }, icon('users', 18)),
      h('div', { class: 'grow' }, h('span', { class: 'kpi-label' }, t('osintperson.familienstand')), h('strong', {}, family.status),
        family.quote ? h('blockquote', {}, `„${family.quote}“`) : null,
        h('div', { class: 'row' }, confBadge(family.confidence), citeButtons([family.source], onCite))));
  }
  return h('div', { class: 'family-box' }, h('span', { class: 'family-icon' }, icon('users', 18)),
    h('div', { class: 'grow' }, h('span', { class: 'kpi-label' }, t('osintperson.familienstand')), h('strong', {}, t('osintperson.keineOeffentlicheAngabe')),
      h('p', { class: 'muted small' }, family?.note || t('osintperson.gisNenntDenFamilienstand'))));
}

const PERSON_KINDS = new Set(['namensbezug', 'beim_namen', 'dateiname', 'seitenbild', 'wikidata']);
const lensUrl = (url) => `https://lens.google.com/uploadbyurl?url=${encodeURIComponent(url)}`;
const tineyeUrl = (url) => `https://tineye.com/search?url=${encodeURIComponent(url)}`;

function imageFigure(img, cand, onCite) {
  const person = PERSON_KINDS.has(img.kind);
  const rev = img.reverse || null;
  const hits = (rev?.pages || []).filter((p) => p.kind !== 'own').length;
  return h('figure', { class: `web-image${cand.portrait === img.id ? ' portrait' : ''}` },
    h('a', { href: img.page_url || img.url, target: '_blank', rel: 'noopener noreferrer' }, h('img', { src: img.thumb, alt: img.alt || img.id, loading: 'lazy' })),
    h('figcaption', {},
      h('div', { class: 'row' }, h('strong', {}, img.id), h('span', { class: `badge ${person ? 'ok' : ''}` }, img.kind_label), confBadge(img.confidence), citeButtons([img.source], onCite)),
      img.alt ? h('p', { class: 'small' }, `„${img.alt}“`) : img.context && img.kind === 'beim_namen' ? h('p', { class: 'small' }, t('osintperson.daneben', { context: img.context })) : null,
      h('p', { class: 'small muted' }, img.host, img.width ? ` · ${img.width} × ${img.height} px` : '', cand.portrait === img.id ? t('osintperson.bildImKopfDer') : ''),
      rev ? h('p', { class: `small rev-line${rev.error ? ' warn' : ''}` }, icon('search', 12),
        rev.error ? t('osintperson.rueckwaertssuche', { error: rev.error }) : hits ? t('osintperson.dasselbeFotoAufWeiteren', { hits }) : t('osintperson.rueckwaertssucheKeineWeiterenSeiten')) : null,
      person && img.url?.startsWith('http') ? h('div', { class: 'row rev-links' }, h('span', { class: 'muted small' }, t('osintperson.selbstSuchen')),
        h('a', { class: 'small', href: lensUrl(img.url), target: '_blank', rel: 'noopener noreferrer' }, t('osintperson.googleLens')),
        h('a', { class: 'small', href: tineyeUrl(img.url), target: '_blank', rel: 'noopener noreferrer' }, t('osintperson.tineye'))) : null));
}

function trailPanel(cand, onCite) {
  const info = cand.image_search || {};
  const trail = cand.image_trail || [];
  if (!info.reverse) return null;
  const label = (item) => item.kind === 'stock' ? h('span', { class: 'badge failed' }, t('osintperson.bildagentur')) : item.named ? h('span', { class: 'badge ok' }, t('osintperson.nenntDenNamen')) : item.opened ? h('span', { class: 'badge' }, t('osintperson.ohneNamensnennung')) : h('span', { class: 'badge' }, t('osintperson.nichtGeoeffnet'));
  return h('div', { class: 'image-trail' },
    h('div', { class: 'row' }, h('h4', { class: 'grow' }, icon('search', 15), t('osintperson.rueckwaertssucheWoIstDasselbe')),
      h('span', { class: 'muted small' }, t('osintperson.fotoSGesuchtFundstelle', { searched: info.searched, pages: info.pages, named: info.named }))),
    trail.length ? h('ul', { class: 'trail-list' }, trail.map((item) => h('li', { class: item.named ? 'named' : item.kind === 'stock' ? 'stock' : '' },
      h('div', { class: 'row' }, label(item), h('a', { class: 'grow', href: item.url, target: '_blank', rel: 'noopener noreferrer' }, item.host),
        h('span', { class: 'muted small' }, t('osintperson.foto', { image: item.image, v2: item.match === 'voll' ? t('osintperson.gleichesBild') : t('osintperson.bildausschnitt') })), item.source ? citeButtons([item.source], onCite) : null),
      item.title ? h('p', { class: 'small' }, item.title) : null,
      item.anchors?.length ? h('p', { class: 'small muted' }, t('osintperson.nenntAuch', { anchors: item.anchors.join(', ') })) : null))) : h('p', { class: 'muted small' }, t('osintperson.keineWeiterenSeitenMit')),
    h('p', { class: 'muted small' }, [
      info.social ? t('osintperson.trefferInSozialenNetzwerken', { social: info.social }) : '',
      info.ignored_similar ? t('osintperson.aehnlichAussehendeBilderVerworfen', { ignored_similar: info.ignored_similar }) : '',
      t('osintperson.seitenMitVollemNamen')].join('')));
}

function galleryPanel(cand, reference, onCite) {
  const images = cand.images || [];
  if (!images.length && !reference && !cand.image_search?.reverse) return null;
  const people = images.filter((i) => PERSON_KINDS.has(i.kind)).length;
  const info = cand.image_search || {};
  return h('section', { class: 'panel glass gallery' },
    h('div', { class: 'finance-head' },
      h('div', {}, h('h3', {}, icon('image', 17), t('osintperson.bilderDerPerson')),
        h('p', { class: 'muted small' }, t('osintperson.fotoSMitNamensbezug', { people, v2: images.length - people }))),
      info.reverse ? null : h('span', { class: 'badge' }, t('osintperson.rueckwaertssucheNichtEingerichtet'))),
    h('div', { class: 'image-grid person-images' },
      reference ? h('figure', { class: 'web-image reference' },
        h('img', { src: reference.thumb, alt: t('osintperson.ihrReferenzbild') }),
        h('figcaption', {}, h('div', { class: 'row' }, h('strong', {}, t('osintperson.ihrReferenzbild')), h('span', { class: 'badge' }, t('osintperson.nurMetadaten'))),
          h('p', { class: 'small muted' }, [reference.taken ? t('osintperson.aufgenommen2', { taken: reference.taken }) : null, reference.camera, reference.gps ? (reference.distance_km !== undefined ? t('osintperson.aufnahmeortVomStandort', { km: km(reference.distance_km) }) : t('osintperson.mitGPSPosition')) : t('osintperson.ohneGPSPosition')].filter(Boolean).join(' · ')),
          reference.vision?.description ? h('p', { class: 'small' }, t('osintperson.umgebung', { description: reference.vision.description })) : null)) : null,
      images.map((img) => imageFigure(img, cand, onCite))),
    trailPanel(cand, onCite),
    h('p', { class: 'muted small' }, t('osintperson.vorschaubilderOhneMetadatenOb')));
}

const portraitOf = (cand) => (cand.images || []).find((i) => i.id === cand.portrait) || null;

function candidateHero(cand, ctx) {
  const active = (cand.positions || []).filter((p) => p.active).length;
  const holdings = (cand.holdings || []).filter((p) => p.active).length;
  const documented = (cand.relations || []).filter((r) => r.confidence !== 'hinweis').length;
  const tile = (label, value, extra) => h('div', { class: 'kpi' }, h('span', { class: 'kpi-label' }, label), h('strong', { class: 'kpi-value' }, String(value)), extra ? h('span', { class: 'trend' }, extra) : null);
  return [
    h('section', { class: 'panel glass person-hero' },
      h('div', { class: 'hero-id' },
        portraitOf(cand) ? h('figure', { class: 'hero-portrait', title: `${portraitOf(cand).kind_label} · ${portraitOf(cand).host}` },
          h('img', { src: portraitOf(cand).thumb, alt: t('osintperson.fotoMitNamensbezug', { name: cand.name }) }),
          h('figcaption', {}, portraitOf(cand).host)) : h('div', { class: 'monogram', 'aria-hidden': 'true' }, initials(cand.name)),
        h('div', { class: 'grow' },
          h('span', { class: 'kpi-label' }, t('osintperson.personenAkteKandidat', { n: cand.n })),
          h('h2', {}, cand.name),
          h('p', { class: 'muted' }, [cand.city, cand.birth_year ? t('osintperson.jahrgang', { birth_year: cand.birth_year }) : null, cand.distance_km !== null && cand.distance_km !== undefined ? t('osintperson.vomStandort', { km: km(cand.distance_km) }) : null].filter(Boolean).join(' · ')),
          h('div', { class: 'tag-cloud' }, cand.active ? h('span', { class: 'tag ok' }, icon('check', 12), t('osintperson.imHandelsregisterAktiv')) : h('span', { class: 'tag' }, t('osintperson.keineAktiveFunktion')),
            cand.sanctions?.length ? h('span', { class: 'tag danger' }, icon('alert', 12), t('osintperson.trefferAufSanktionsliste')) : h('span', { class: 'tag ok' }, icon('shield', 12), t('osintperson.keineSanktionstreffer')),
            cand.wikidata ? h('span', { class: 'tag' }, t('osintperson.wikidataEintrag')) : null,
            cand.via?.kind === 'firma' ? h('span', { class: 'tag via' }, icon('building', 12), t('osintperson.gefundenUeberDenRegisterauszug', { company: cand.via.company })) : null,
            cand.via?.kind === 'impressum' ? h('span', { class: 'tag via' }, icon('doc', 12), t('osintperson.gefundenUeberDasImpressum', { host: cand.via.host })) : null,
            cand.via?.kind === 'website' ? h('span', { class: 'tag via' }, icon('globe', 12), t('osintperson.gefundenUeberDieAngegebene', { host: cand.via.host })) : null)),
        h('div', { class: 'hero-match' }, matchRing(cand.match, 92), h('small', { class: 'muted' }, t('osintperson.uebereinstimmung')))),
      h('ul', { class: 'reasons' }, (cand.reasons || []).map((reason) => h('li', {}, icon(DOUBT.test(reason) ? 'info' : 'check', 13), reason))),
      h('div', { class: 'hero-grid' },
        h('dl', { class: 'facts person-facts' }, (cand.facts || []).slice(0, 10).map((f) => [h('dt', {}, f.label),
          h('dd', {}, h('span', {}, String(f.value)), confBadge(f.confidence), citeButtons([f.source], ctx.onCite))])),
        h('div', { class: 'hero-side' }, familyBox(cand.family, ctx.onCite), confidenceBar(cand.confidence_counts),
          ctx.canDossier ? h('button', { class: 'btn primary', type: 'button', onClick: (event) => ctx.makeDossier(cand, event.currentTarget) }, icon('folder', 15), t('osintperson.alsPersonenAkteAnlegen')) : null))),
    h('div', { class: 'kpis person-kpis' },
      tile(t('osintperson.aktiveFunktionen'), active, t('osintperson.inTotal', { n: (cand.positions || []).length })),
      tile(t('osintperson.beteiligungen'), holdings, (cand.holdings || []).filter((x) => x.active && x.share).map((x) => `${x.share.toLocaleString(locale())} %`).join(' · ') || null),
      tile(t('osintperson.firmen'), (cand.companies || []).length, (cand.companies || []).filter((c) => c.website_checked).length ? t('osintperson.websitesGeprueft', { filterCount: (cand.companies || []).filter((c) => c.website_checked).length }) : null),
      tile(t('osintperson.verbindungen'), documented, (cand.relations || []).some((r) => r.confidence === 'hinweis') ? t('osintperson.hinweise', { filterCount: (cand.relations || []).filter((r) => r.confidence === 'hinweis').length }) : null),
      tile(t('osintperson.presse'), (cand.press || []).length, (cand.press || []).filter((p) => p.regional).length ? t('osintperson.ausLokalzeitungen', { filterCount: (cand.press || []).filter((p) => p.regional).length }) : null),
      tile(t('osintperson.bilder'), (cand.images || []).length, cand.image_search?.named ? t('osintperson.fundstelleNPerRueckwaertssuche', { named: cand.image_search.named }) : null)),
  ];
}

function rolesPanel(cand, onCite) {
  const pos = cand.positions || [];
  const hold = cand.holdings || [];
  if (!pos.length && !hold.length) return null;
  const table = (head, rows) => h('div', { class: 'table-wrap' }, h('table', { class: 'data compact' }, h('thead', {}, h('tr', {}, head.map((item) => h('th', {}, item)))), h('tbody', {}, rows)));
  const src = (cand.facts || []).find((f) => f.confidence === 'amtlich')?.source;
  return h('section', { class: 'panel glass' },
    h('h3', {}, icon('building', 17), t('osintperson.funktionenUndBeteiligungen'), confBadge('amtlich'), citeButtons([src], onCite)),
    pos.length ? [h('h4', { class: 'sub-head' }, t('osintperson.funktionen')), table([t('osintperson.firma'), t('osintperson.funktion'), t('osintperson.zeitraum')], pos.map((p) => h('tr', { class: p.active ? '' : 'inactive' },
      h('td', {}, h('strong', {}, p.company)), h('td', {}, p.role), h('td', { class: 'nowrap small' }, `${dateDe(p.since) || '?'} – ${p.until ? dateDe(p.until) : t('osintperson.today')}`))))] : null,
    hold.length ? [h('h4', { class: 'sub-head' }, t('osintperson.beteiligungen')), table([t('osintperson.firma'), t('osintperson.art'), t('osintperson.anteil'), t('osintperson.zeitraum')], hold.map((p) => h('tr', { class: p.active ? '' : 'inactive' },
      h('td', {}, h('strong', {}, p.company)), h('td', {}, p.relation),
      h('td', { class: 'n' }, p.share !== null && p.share !== undefined ? h('span', { class: 'share' }, h('i', { style: { width: `${Math.min(p.share, 100)}%` } }), `${p.share.toLocaleString(locale())} %`) : '–'),
      h('td', { class: 'nowrap small' }, `${dateDe(p.since) || '?'} – ${p.until ? dateDe(p.until) : t('osintperson.today')}`))))] : null);
}

function companiesPanel(companies, onCite) {
  if (!companies?.length) return null;
  return h('section', { class: 'panel glass' },
    h('h3', {}, icon('building', 17), t('osintperson.firmen2', { companiesCount: companies.length })),
    h('div', { class: 'company-cards' }, companies.map((c) => h('article', { class: `company-card${c.status_label && c.status_label !== 'aktiv' ? ' inactive' : ''}` },
      h('div', { class: 'row' }, h('strong', { class: 'grow' }, c.name), h('span', { class: `badge ${c.status_label === 'aktiv' ? 'ok' : 'failed'}` }, c.status_label || '–'), citeButtons([c.source], onCite)),
      h('small', { class: 'muted' }, [c.register, c.address || c.city].filter(Boolean).join(' · ')),
      c.purpose ? h('p', { class: 'small' }, c.purpose) : null,
      h('div', { class: 'tag-cloud' }, (c.roles || []).map((role) => h('span', { class: 'tag' }, role)),
        c.open_insolvency ? h('span', { class: 'tag danger' }, t('osintperson.insolvenzverfahren')) : null,
        c.website ? h('a', { class: 'tag link-tag', href: c.website, target: '_blank', rel: 'noopener noreferrer' }, icon('external', 11), c.website.replace(/^https?:\/\/(www\.)?/, '')) : null,
        c.website_checked ? h('span', { class: `tag ${c.website_mentions_person ? 'ok' : ''}` }, c.website_mentions_person ? t('osintperson.websiteNenntDiePerson') : t('osintperson.websiteGeprueft')) : null),
      (c.management || []).length > 1 ? h('p', { class: 'muted small' }, t('osintperson.leitung'), c.management.map((m) => `${m.name} (${m.role})`).join(', ')) : null))));
}

/** Unternehmen, die die Person laut Impressum selbst betreibt – auch ohne Handelsregistereintrag. */
function businessesPanel(businesses) {
  if (!businesses?.length) return null;
  return h('section', { class: 'panel glass' },
    h('h3', {}, icon('doc', 17), t('osintperson.unternehmenLautImpressum', { businessesCount: businesses.length }), confBadge('selbst')),
    h('div', { class: 'company-cards' }, businesses.map((b) => h('article', { class: 'company-card' },
      h('div', { class: 'row' }, h('strong', { class: 'grow' }, b.name), h('span', { class: `badge ${b.registered ? 'ok' : ''}` }, b.registered ? t('osintperson.imRegister') : t('osintperson.nichtEingetragen'))),
      h('small', { class: 'muted' }, [b.register, [b.street, [b.postal_code, b.city].filter(Boolean).join(' ')].filter(Boolean).join(', '), b.vat_id ? t('osintperson.ustIdNr', { vat_id: b.vat_id }) : null].filter(Boolean).join(' · ')),
      h('div', { class: 'tag-cloud' }, h('a', { class: 'tag link-tag', href: b.url, target: '_blank', rel: 'noopener noreferrer' }, icon('external', 11), b.host),
        b.registered ? null : h('span', { class: 'tag' }, t('osintperson.geschaeftsanschriftNurBisZum')))))),
    h('p', { class: 'muted small' }, t('osintperson.einzelunternehmenUndFreiberuflerStehen')));
}

function mentionsPanel(mentions, onCite) {
  if (!mentions?.length) return null;
  return h('section', { class: 'panel glass' },
    h('h3', {}, icon('globe', 17), t('osintperson.fundstellenAufWebsites', { mentionsCount: mentions.length })),
    h('ul', { class: 'mentions' }, mentions.map((m) => h('li', {},
      h('div', { class: 'row' }, h('span', { class: 'tag' }, m.page), h('a', { class: 'grow', href: m.url, target: '_blank', rel: 'noopener noreferrer' }, m.host),
        m.via ? h('span', { class: 'tag via' }, icon('image', 11), m.via) : m.photo ? h('span', { class: 'tag via' }, icon('image', 11), t('osintperson.fotoAuchHier', { photo: m.photo })) : null,
        confBadge(m.confidence), citeButtons([m.source], onCite)),
      m.snippet ? h('p', { class: 'small' }, m.snippet) : null))));
}

function pressPanel(press, onCite, title = t('osintperson.presse'), note = '') {
  if (!press?.length) return null;
  return h('section', { class: 'panel glass' },
    h('h3', {}, icon('letter', 17), `${title} (${press.length})`),
    note ? h('p', { class: 'muted small' }, note) : null,
    h('ul', { class: 'press-list' }, press.map((p) => h('li', { class: p.confidence === 'hinweis' ? 'weak' : '' },
      h('div', { class: 'row' }, p.regional ? h('span', { class: 'tag local' }, icon('globe', 11), p.paper || t('osintperson.lokalzeitung')) : h('span', { class: 'tag' }, p.domain),
        p.date ? h('span', { class: 'muted small' }, dateDe(p.date)) : null, h('span', { class: 'grow' }), confBadge(p.confidence), citeButtons([p.source], onCite)),
      h('a', { href: p.url, target: '_blank', rel: 'noopener noreferrer' }, h('strong', {}, p.title)),
      p.snippet ? h('p', { class: 'small' }, p.snippet) : null,
      p.basis ? h('p', { class: 'muted small' }, p.basis) : null))));
}

function surnamePanel(companies, onCite) {
  if (!companies?.length) return null;
  return h('section', { class: 'panel glass' },
    h('div', { class: 'finance-head' }, h('div', {}, h('h3', {}, icon('users', 17), t('osintperson.gleicherNachnameInDer')),
      h('p', { class: 'muted small' }, t('osintperson.firmenMitDemNachnamen'))), confBadge('hinweis')),
    h('div', { class: 'company-cards' }, companies.map((c) => h('article', { class: 'company-card' },
      h('div', { class: 'row' }, h('strong', { class: 'grow' }, c.name), c.distance_km !== null && c.distance_km !== undefined ? h('span', { class: 'tag' }, km(c.distance_km)) : null, citeButtons([c.source], onCite)),
      h('small', { class: 'muted' }, [c.register, c.address || c.city].filter(Boolean).join(' · ')),
      (c.people || []).length ? h('p', { class: 'small' }, c.people.map((p) => `${p.name} (${p.role})`).join(', ')) : null,
      h('div', { class: 'tag-cloud' }, c.website_checked ? h('span', { class: 'tag' }, t('osintperson.websiteGelesen')) : null,
        c.mentions?.length ? h('span', { class: 'tag ok' }, t('osintperson.nenntKandidat', { mentions: c.mentions.join(', ') })) : null,
        c.website ? h('a', { class: 'tag link-tag', href: c.website, target: '_blank', rel: 'noopener noreferrer' }, icon('external', 11), c.website.replace(/^https?:\/\/(www\.)?/, '')) : null)))));
}

function localPressPanel(local) {
  if (!local?.regions?.length) return null;
  return h('details', { class: 'panel glass local-press' },
    h('summary', {}, icon('letter', 16), t('osintperson.durchsuchteLokalzeitungenTreffer', { reduce: local.regions.reduce((n, r) => n + r.papers.length, 0), v2: local.found || 0 })),
    local.regions.map((region) => [h('h4', { class: 'sub-head' }, region.state), h('div', { class: 'tag-cloud' }, region.papers.map((p) => h('span', { class: 'tag' }, p.name)))]),
    h('p', { class: 'muted small' }, t('osintperson.nurFreiZugaenglicheArtikel')));
}

function omittedPanel(items) {
  if (!items?.length) return null;
  return h('section', { class: 'panel glass omitted' },
    h('h3', {}, icon('lock', 17), t('osintperson.wasGisBewusstNicht')),
    h('div', { class: 'omitted-grid' }, items.map((item) => h('div', { class: 'omitted-item' }, h('strong', {}, item.title), h('p', { class: 'muted small' }, item.text)))));
}

function candidateSwitch(candidates, selected, onPick) {
  if (candidates.length < 2) return null;
  return h('div', { class: 'cand-switch', role: 'tablist', 'aria-label': t('osintperson.kandidaten') }, candidates.map((c) => h('button', {
    type: 'button', role: 'tab', class: `cand-tab glass${c.n === selected ? ' active' : ''}`, 'aria-selected': String(c.n === selected),
    onClick: () => onPick(c.n),
  }, matchRing(c.match, 54), h('span', { class: 'grow' }, h('strong', {}, `${c.n}. ${c.name}`),
    h('small', { class: 'muted block' }, [c.city, c.birth_year ? t('osintperson.jg', { birth_year: c.birth_year }) : null, c.distance_km !== null && c.distance_km !== undefined ? km(c.distance_km) : null].filter(Boolean).join(' · ')),
    h('small', { class: 'muted block clamp' }, (c.positions || []).filter((p) => p.active).map((p) => `${p.role}, ${p.company}`).join(' · ') || t('osintperson.keineAktiveFunktion'))))));
}

/** Ausgangslage: Karte mit Standort, Wohnorten der Kandidaten und Aufnahmeort, daneben die Angaben. */
function inputsPanel(data, section, result) {
  const loc = section.location;
  const mapImg = h('img', { class: 'case-map', alt: t('osintperson.karteStandortUndWohnorte'), src: `/api/osint/cases/${data.id}/map.png?v=${section.phase}-${(section.candidates || []).length}` });
  mapImg.addEventListener('error', () => mapImg.replaceWith(h('div', { class: 'map-empty' }, icon('globe', 22), h('span', { class: 'muted small' }, loc ? t('osintperson.karteNichtVerfuegbar') : t('osintperson.keinStandortAngegebenGis')))));
  const img = section.image;
  // wie maps.near_km: weiter entfernte Wohnorte zeigt die Karte nicht, sie stehen in der Legende
  const limit = loc ? Math.max((loc.radius_km || 10) * 4, 50) : Infinity;
  const far = (section.candidates || []).filter((c) => c.distance_km !== null && c.distance_km !== undefined && c.distance_km > limit);
  return h('section', { class: 'panel glass person-inputs-view' },
    h('div', { class: 'map-frame' }, mapImg,
      h('div', { class: 'map-legend' }, loc ? h('span', {}, h('i', { class: 'm-ziel' }), t('osintperson.angegebenerStandort')) : null, h('span', {}, h('i', { class: 'm-kandidat' }), t('osintperson.ortLautRegisterOder')),
        img?.gps ? h('span', {}, h('i', { class: 'm-bild' }), t('osintperson.aufnahmeortDesBildes')) : null,
        far.length ? h('span', { class: 'far' }, t('osintperson.ausserhalbDerKarte', { map: far.map((c) => `${c.n}. ${c.city} (${km(c.distance_km)})`).join(', ') })) : null)),
    h('div', { class: 'inputs-side' },
      h('h3', {}, icon('radar', 17), t('osintperson.ausgangslage')),
      h('dl', { class: 'facts wide' },
        h('dt', {}, t('osintperson.gesucht')), h('dd', {}, section.query),
        h('dt', {}, t('osintperson.standort')), h('dd', {}, loc ? t('osintperson.umkreis2', { v1: loc.name || loc.label, km: km(loc.radius_km) }) : t('osintperson.ohneOrt')),
        h('dt', {}, t('osintperson.bild')), h('dd', {}, img ? [img.name, img.gps ? (img.distance_km !== undefined ? t('osintperson.aufnahmeortVomStandort2', { km: km(img.distance_km) }) : t('osintperson.mitGPS')) : t('osintperson.ohneGPS')] : t('osintperson.ohneBild')),
        data.options?.role ? [h('dt', {}, t('osintperson.berufBehoerde')), h('dd', {}, data.options.role)] : null,
        h('dt', {}, t('osintperson.prueftiefe')), h('dd', {}, section.mode_label, section.phase === 'schnell' && data.status === 'laeuft' ? t('osintperson.tiefeRechercheLaeuft') : ''),
        h('dt', {}, t('osintperson.anlass')), h('dd', {}, `${data.purpose_label}${data.purpose_note ? ` – ${data.purpose_note}` : ''}`),
        h('dt', {}, t('osintperson.gleichnamige')), h('dd', {}, section.register ? t('osintperson.imHandelsregisterAlsKandidaten', { v1: section.considered || 0, count: (section.candidates || []).length }) : t('osintperson.handelsregisterNichtEingerichtet'))),
      h('p', { class: 'muted small' }, t('osintperson.anfragenBelege', { v1: result.request_count ?? 0, count: (result.sources || []).length, duration: duration(result.duration_ms || 0) }))));
}

/** Ansicht einer Personenprüfung. ctx: onCite, sources (Element), log (Element). Kandidat aus ?kandidat=n. */
export function personView(data, ctx) {
  const result = data.result || {};
  const section = result.sections?.person;
  const running = data.status === 'laeuft';
  if (!section) return [];
  const candidates = section.candidates || [];
  let selected = Number(new URLSearchParams(location.hash.split('?')[1] || '').get('kandidat')) || candidates[0]?.n || 0;
  if (!candidates.some((c) => c.n === selected)) selected = candidates[0]?.n || 0;
  const holder = h('div', { class: 'person-body' });

  async function makeDossier(cand, button) {
    button.disabled = true;
    try {
      const dossier = await post(`/osint/cases/${data.id}/candidates/${cand.n}/dossier`);
      toast(t('osintperson.personenAkteAngelegt', { title: dossier.title }));
      navigate(`#/recherche/akte/${dossier.id}`);
    } catch (error) { toast(error.message, 'error'); button.disabled = false; }
  }

  function drawCandidate() {
    const cand = candidates.find((c) => c.n === selected);
    if (!cand) {
      const done = section.searched || {};
      const tried = [
        done.queries?.length ? [t('osintperson.namenssucheImHandelsregister'), done.queries.map((q) => `„${q}“`).join(', ')] : null,
        done.companies ? [section.company_hint ? t('osintperson.registerauszugDerFirma', { company_hint: section.company_hint }) : t('osintperson.registerauszuegeVonFirmenMit'),
          done.companies.checked?.length ? done.companies.checked.map((c) => c.name).join(', ') : t('osintperson.keinePassendeFirmaGefunden')] : null,
        done.imprint ? [t('osintperson.impressenImNetz'), done.imprint.searched ? (done.imprint.hosts?.length ? done.imprint.hosts.map((x) => x.host).join(', ') : t('osintperson.keinePassendeSeite')) : t('osintperson.nichtDurchsuchtDieWebsuche')] : null,
      ].filter(Boolean);
      clear(holder, h('section', { class: 'panel glass empty-person' }, icon('user', 26),
        h('h2', {}, running ? t('osintperson.nochKeineKandidaten') : result.sections?.scout?.facts?.length ? t('osintperson.keinEintragImHandelsregister') : t('osintperson.keinePassendePersonGefunden')),
        result.sections?.scout?.facts?.length ? h('p', { class: 'note ok-note' }, icon('spark', 14), h('span', {}, h('strong', {}, t('osintperson.derKIErmittlerHat', { factsCount: result.sections.scout.facts.length })), t('osintperson.etwaBeiBehoerdenIn'), h('a', { href: '#ki-ermittler', onClick: (e) => { e.preventDefault(); document.getElementById('ki-ermittler')?.scrollIntoView({ behavior: 'smooth' }); } }, t('osintperson.zuDenFunden')))) : null,
        h('p', { class: 'muted' }, section.register
          ? t('osintperson.gisHatDiePerson')
          : t('osintperson.fuerFunktionenUndBeteiligungen')),
        tried.length ? h('dl', { class: 'facts wide tried' }, tried.map(([k, v]) => [h('dt', {}, k), h('dd', {}, v)])) : null,
        !running && section.register && !section.company_hint ? h('p', { class: 'note' }, icon('bolt', 14), h('span', {}, h('strong', {}, t('osintperson.tipp')), t('osintperson.kennenSieDieFirma'),
          h('a', { href: `#/recherche?art=personcheck&name=${encodeURIComponent(section.query || data.target)}` }, t('osintperson.erneutSuchenUndDie')), t('osintperson.dannLiestGisDeren'))) : null),
      pressPanel(section.unassigned_press, ctx.onCite), surnamePanel(section.surname_companies, ctx.onCite));
      return;
    }
    const graph = graphSvg(cand.graph || {});
    const charts = (cand.charts || []).filter((c) => c.svg);
    clear(holder,
      candidateHero(cand, { onCite: ctx.onCite, makeDossier, canDossier: !running || section.phase === 'schnell' }),
      cand.findings?.length ? h('section', { class: 'panel glass' }, h('h3', {}, icon('alert', 17), t('osintperson.befunde')),
        h('ol', { class: 'findings' }, cand.findings.map((f) => h('li', { class: `finding sev-${f.severity}` },
          h('div', { class: 'finding-head' }, h('strong', {}, f.title), citeButtons(f.sources, ctx.onCite)), f.detail ? h('p', {}, f.detail) : null)))) : null,
      h('div', { class: 'case-grid' },
        h('div', { class: 'case-col' },
          timelinePanel(cand.timeline),
          rolesPanel(cand, ctx.onCite),
          companiesPanel(cand.companies, ctx.onCite),
          businessesPanel(cand.businesses),
          mentionsPanel(cand.mentions, ctx.onCite),
          pressPanel(cand.press, ctx.onCite)),
        h('div', { class: 'case-col' },
          h('section', { class: 'panel glass' }, h('h3', {}, icon('network', 17), t('osintperson.verbindungen')), graph, relationsList(cand.relations, ctx.onCite)),
          charts.map((chart) => h('section', { class: 'panel glass' }, chartCard(chart))))),
      galleryPanel(cand, section.image, ctx.onCite));
  }
  function pick(n) {
    selected = n;
    history.replaceState(null, '', `#/recherche/${data.id}?kandidat=${n}`);
    holder.parentElement?.querySelectorAll('.cand-tab').forEach((tab, i) => {
      const on = candidates[i]?.n === n;
      tab.classList.toggle('active', on); tab.setAttribute('aria-selected', String(on));
    });
    drawCandidate();
  }
  drawCandidate();

  const steps = data.progress?.steps || [];
  return [
    running ? h('div', { class: 'callout glass deep-running' }, h('span', { class: 'spinner' }),
      h('span', { class: 'grow' }, h('strong', {}, t('osintperson.schnellesErgebnisDieTiefe')), t('osintperson.firmenWebsitesNachnameIn')),
      h('span', { class: 'step-pills' }, steps.map((step) => h('span', { class: `pill${step.state === 'fertig' ? ' done' : ''}`, title: step.label }, step.state === 'fertig' ? icon('check', 11) : null, step.label)))) : null,
    result.errors?.length ? h('div', { class: 'callout glass warn' }, icon('alert', 17), h('span', {}, h('strong', {}, t('osintperson.nichtAlleQuellenHaben')), result.errors.map((e) => `${e.source_name}: ${e.message}`).join(' · '))) : null,
    ctx.live || null,
    inputsPanel(data, section, result),
    candidateSwitch(candidates, selected, pick),
    holder,
    ctx.scout || null,
    ctx.linked || null,
    ctx.leads || null,
    candidates.length ? surnamePanel(section.surname_companies, ctx.onCite) : null,
    (section.public_namesakes || []).length ? h('section', { class: 'panel glass' }, h('h3', {}, icon('book', 17), t('osintperson.bekannteNamensvetternWikidata')),
      h('ul', { class: 'plain' }, section.public_namesakes.map((p) => h('li', {}, h('a', { href: p.url, target: '_blank', rel: 'noopener noreferrer' }, p.label), p.description ? ` – ${p.description}` : '', citeButtons([p.source], ctx.onCite))))) : null,
    candidates.length ? pressPanel(section.unassigned_press, ctx.onCite, t('osintperson.presseOhneEindeutigeZuordnung'), t('osintperson.dieseArtikelNennenDen')) : null,
    localPressPanel(section.local_press),
    omittedPanel(section.omitted),
    h('div', { class: 'case-grid' }, h('div', { class: 'case-col' }, ctx.sources), h('div', { class: 'case-col' }, ctx.log)),
  ];
}

/** Fortschritt einer Personenprüfung, bevor das erste Ergebnis da ist. */
export function personProgress(data) {
  const steps = data.progress?.steps || [];
  const loc = data.options?.location;
  return h('section', { class: 'panel glass progress-panel' },
    h('div', { class: 'radar-anim', 'aria-hidden': 'true' }, h('i'), h('i'), h('i')),
    h('div', {}, h('h2', {}, t('osintperson.gisPrueft', { target: data.target, v2: loc ? t('osintperson.imUmkreisVon', { v1: loc.name || loc.label }) : '' })),
      h('ul', { class: 'progress-steps' }, steps.map((step) => h('li', { class: step.state === 'fertig' ? 'done' : '' },
        step.state === 'fertig' ? icon('check', 15) : h('span', { class: 'spinner' }), step.label))),
      scoutLive(data.progress)));
}

// --- Momentaufnahme in der Recherche-Akte ------------------------------------------------------------------
export function personSnapshot(item, onSource) {
  const d = item.data || {};
  return (d.person || []).map((cand) => h('div', { class: 'person-snap' },
    h('div', { class: 'row' }, h('div', { class: 'monogram small', 'aria-hidden': 'true' }, initials(cand.name)),
      h('div', { class: 'grow' }, h('strong', {}, cand.name), h('small', { class: 'muted block' }, [cand.city, cand.birth_year ? t('osintperson.jahrgang', { birth_year: cand.birth_year }) : null, t('osintperson.personenpruefungVom', { case_created_at: dateTime(d.case_created_at) })].filter(Boolean).join(' · '))),
      matchRing(cand.match, 54)),
    h('dl', { class: 'facts wide' }, (cand.facts || []).slice(0, 8).map((f) => [h('dt', {}, f.label), h('dd', {}, String(f.value), ' ', confBadge(f.confidence))])),
    familyBox(cand.family, onSource || (() => {})),
    (cand.relations || []).length ? h('div', {}, h('h4', { class: 'sub-head' }, t('osintperson.verbindungen')), h('ul', { class: 'plain' }, cand.relations.slice(0, 8).map((r) => h('li', {}, h('strong', {}, r.name), ` – ${r.relation} `, confBadge(r.confidence))))) : null,
    (cand.images || []).length ? h('div', { class: 'snap-images' }, cand.images.map((img) => h('a', { href: img.page_url || img.url, target: '_blank', rel: 'noopener noreferrer', title: img.alt || img.kind_label }, h('img', { src: img.thumb, alt: img.alt || img.id, loading: 'lazy' })))) : null,
    (cand.charts || []).filter((c) => c.svg).length ? h('details', { class: 'snap-charts', open: true }, h('summary', {}, icon('chart', 14), t('osintperson.grafiken')),
      h('div', { class: 'snap-chart-grid' }, cand.charts.filter((c) => c.svg).map((c) => chartCard(c)))) : null,
    h('p', { class: 'small' }, item.case_available ? h('a', { href: `#/recherche/${item.case_id}?kandidat=${cand.n}` }, icon('external', 13), t('osintperson.vollstaendigePruefungMitAllen'))
      : h('span', { class: 'muted' }, t('osintperson.dieVollstaendigePruefungWurde')))));
}
