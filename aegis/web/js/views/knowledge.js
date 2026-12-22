// Wissensdatenbanken: Übersicht, Dokumente hochladen, Testsuche, Quellenansicht.
// i18n: all texts from the catalog
import { api, del, get, patch, post } from '../api.js';
import { navigate, ROLE_LABELS, state } from '../app.js';
import { lazy, t, tn } from '../i18n.js';
import { bytes, clear, confirmDialog, dateTime, field, h, icon, modal, num, toast, whenDropdownsClosed } from '../ui.js';

const STATUS = lazy(() => ({
  wartet: [t('knowledge.inWarteschlange'), 'pending'], verarbeitet: [t('knowledge.wirdIndexiert'), 'pending'],
  indexiert: [t('knowledge.indexiert'), 'ok'], fehler: [t('knowledge.fehler'), 'failed'],
}));
const isAdmin = () => state.user.role === 'admin';

const SCOPES = lazy(() => [
  { id: 'auto', label: t('knowledge.automatisch'), help: t('knowledge.mitPersonenOderKontakten') },
  { id: 'immer', label: t('knowledge.immerDurchsuchen'), help: t('knowledge.allgemeinesWissenZB') },
  { id: 'passend', label: t('knowledge.nurBeiTreffer'), help: t('knowledge.nurWennEineEingetragene') },
]);
const terms = (value) => value.split(/[,;\n]/).map((part) => part.trim()).filter(Boolean);

/** Kontakte aus dem WhatsApp-Agenten zum Anhaken (leer, wenn der Agent für den Nutzer nicht freigegeben ist). */
async function loadContacts() {
  try { return await get('/whatsapp/contacts'); } catch { return []; }
}

function contactPicker(contacts, selected) {
  const chosen = new Set(selected);
  const search = h('input', { type: 'search', class: 'doc-filter', placeholder: t('knowledge.kontaktSuchen'), 'aria-label': t('knowledge.kontaktSuchen2') });
  const list = h('div', { class: 'contact-pick' });
  const draw = () => {
    const q = search.value.trim().toLowerCase();
    const shown = contacts.filter((c) => chosen.has(c.id) || !q || c.name.toLowerCase().includes(q)).slice(0, 60);
    clear(list, shown.length ? shown.map((c) => h('label', { class: `pick-chip ${chosen.has(c.id) ? 'on' : ''}` },
      h('input', { type: 'checkbox', checked: chosen.has(c.id), onChange: (event) => { if (event.target.checked) chosen.add(c.id); else chosen.delete(c.id); draw(); } }),
      h('span', { class: 'wa-avatar tiny' }, c.name.slice(0, 1).toUpperCase()), c.name)) : h('span', { class: 'muted small' }, t('knowledge.keinKontaktGefunden')));
  };
  search.addEventListener('input', draw);
  draw();
  return { el: h('div', {}, contacts.length > 8 ? search : null, list), value: () => [...chosen] };
}

/** Lokale Embedding-Modelle (für „nur lokal indexieren“) – leer, wenn die Abfrage scheitert. */
async function loadEmbeddings() {
  try { return await get('/kb/embeddings'); } catch { return null; }
}

/** Qwen3-Embedding auf den vorgeschlagenen Rechner laden (Lokale KI). */
async function downloadEmbedding(emb, model) {
  await post('/lokal/download', { node: emb?.recommended?.node || 'hier', model });
  toast(t('knowledge.wirdGeladenWartendeDokumente', { model }));
}

/** „Indexierung“: über die API oder nur lokal mit einem Embedding-Modell auf dem eigenen Rechner. */
function indexingField(kb, emb) {
  const state_ = { value: kb?.indexing || (emb?.default_indexing) || 'api' };
  const installed = (emb?.installed || []).map((m) => m.name);
  const rec = emb?.recommended;
  const current = kb?.indexing === 'lokal' && kb?.embed_provider === 'ollama' ? kb.embed_model : '';
  const options = [...new Set([current, emb?.chosen, rec?.tag, ...installed, ...(emb?.catalog || []).map((m) => m.tag)].filter(Boolean))];
  const label = (tag) => {
    const spec = (emb?.catalog || []).find((m) => m.tag === tag);
    const where = (emb?.installed || []).find((m) => m.name === tag);
    return `${spec ? spec.name : tag}${tag === rec?.tag ? t('knowledge.vorschlag') : ''}${where ? t('knowledge.auf', { nodes: where.nodes.join(', ') }) : t('knowledge.nichtGeladen')}`;
  };
  // Vorauswahl: das bisherige Modell der Datenbank, sonst ein schon geladenes, sonst der Vorschlag für die Hardware
  const preferred = current || (installed.includes(emb?.chosen) ? emb.chosen : installed[0] || rec?.tag || emb?.chosen);
  const model = h('select', { 'aria-label': t('knowledge.lokalesEmbeddingModell') },
    options.map((tag) => h('option', { value: tag, selected: tag === preferred }, label(tag))));
  const info = h('div', { class: 'embed-info' });
  const drawInfo = () => {
    const tag = model.value;
    const ready = installed.includes(tag);
    clear(info, rec ? h('div', { class: `embed-rec ${ready ? 'ok' : ''}` },
      icon(ready ? 'check' : 'spark', 14),
      h('span', {}, ready ? h('span', {}, h('strong', {}, label(tag).split(' · ')[0]), t('knowledge.istGeladenTexteUnd'))
        : h('span', {}, h('strong', {}, t('knowledge.vorschlag2', { name: rec.name })), t('knowledge.gb', { size_gb: rec.size_gb, why: rec.why }))),
      !ready && isAdmin() ? h('button', { class: 'btn small', type: 'button', onClick: async (event) => {
        event.currentTarget.disabled = true; await downloadEmbedding(emb, tag);
      } }, icon('download', 14), t('knowledge.loadModel', { tag })) : null) : null);
  };
  model.addEventListener('change', drawInfo);
  const localBox = h('div', { class: 'form-sub' },
    h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('knowledge.lokalesEmbeddingModell')), model,
      h('span', { class: 'field-help' }, t('knowledge.einChatModellWie'))),
    info);
  const segmented = h('div', { class: 'segmented', role: 'radiogroup', 'aria-label': t('knowledge.indexierung') });
  const help = h('span', { class: 'field-help' });
  const draw = () => {
    clear(segmented, [['api', t('knowledge.ueberDieAPI')], ['lokal', t('knowledge.nurLokal')]].map(([id, text]) => h('button', {
      type: 'button', role: 'radio', 'aria-checked': String(state_.value === id), class: state_.value === id ? 'active' : '',
      onClick: () => { state_.value = id; draw(); },
    }, id === 'lokal' ? icon('lock', 14) : icon('globe', 14), text)));
    localBox.hidden = state_.value !== 'lokal';
    help.textContent = state_.value === 'lokal'
      ? t('knowledge.vektorenRechnetEinEmbedding')
      : t('knowledge.vektorenRechnetDerEmbedding', { v1: emb?.api_model || t('knowledge.zBMistral') });
    drawInfo();
  };
  draw();
  return {
    el: h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('knowledge.indexierung')), segmented, help, localBox),
    value: () => state_.value,
    model: () => (state_.value === 'lokal' ? model.value : null),
  };
}

async function kbForm(kb, onSaved) {
  const [contacts, emb] = await Promise.all([loadContacts(), loadEmbeddings()]);
  const indexing = indexingField(kb, emb);
  const name = h('input', { type: 'text', value: kb?.name || '', required: true, placeholder: t('knowledge.zBPersonalhandbuchOder') });
  const description = h('textarea', { rows: 2, placeholder: t('knowledge.wofuerIstDieseWissensdatenbank') }, kb?.description || '');
  const roles = kb?.roles || ['admin', 'manager', 'mitarbeiter'];
  const boxes = ['manager', 'mitarbeiter'].map((role) => h('label', { class: 'check-row' },
    h('input', { type: 'checkbox', value: role, checked: roles.includes(role) }), h('span', {}, h('strong', {}, ROLE_LABELS[role]))));
  const isPerson = !!(kb?.persons?.length || kb?.contacts?.length);
  const kind = { value: isPerson ? 'person' : 'thema' };
  const persons = h('input', { type: 'text', value: (kb?.persons || []).join(', '), placeholder: t('knowledge.zBMamaPetra') });
  const keywords = h('input', { type: 'text', value: (kb?.keywords || []).join(', '), placeholder: t('knowledge.zBGeburtstagGarten') });
  const scope = h('select', {}, SCOPES.map((sc) => h('option', { value: sc.id, selected: (kb?.scope || 'auto') === sc.id }, sc.label)));
  const scopeHelp = h('span', { class: 'field-help' });
  const syncHelp = () => { scopeHelp.textContent = SCOPES.find((sc) => sc.id === scope.value)?.help || ''; };
  scope.addEventListener('change', syncHelp);
  syncHelp();
  const autoFile = h('input', { type: 'checkbox', checked: kb ? kb.auto_file !== false : true });
  const picker = contactPicker(contacts, (kb?.contacts || []).map((c) => c.id));
  const personBox = h('div', { class: 'form-sub' },
    field(t('knowledge.personen'), persons, t('knowledge.namenUndSpitznamenDurch')),
    contacts.length ? h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('knowledge.whatsappKontakteVerknuepfen')), picker.el,
      h('span', { class: 'field-help' }, t('knowledge.verknuepfungenSindPrivatSie'))) : null);
  const segmented = h('div', { class: 'segmented', role: 'radiogroup', 'aria-label': t('knowledge.artDerDatenbank') });
  const drawKind = () => {
    clear(segmented, [['thema', t('knowledge.allgemeinesWissenThema')], ['person', t('knowledge.ueberEinePerson')]].map(([id, label]) => h('button', {
      type: 'button', role: 'radio', 'aria-checked': String(kind.value === id), class: kind.value === id ? 'active' : '',
      onClick: () => { kind.value = id; if (id === 'person' && !persons.value.trim() && name.value.trim()) persons.value = name.value.trim(); drawKind(); },
    }, label)));
    personBox.hidden = kind.value !== 'person';
  };
  drawKind();
  modal({
    title: kb ? t('knowledge.wissensdatenbankBearbeiten') : t('knowledge.neueWissensdatenbank'),
    wide: true,
    body: h('div', { class: 'form' }, field(t('knowledge.name'), name), field(t('knowledge.beschreibung'), description),
      h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('knowledge.worumGehtEs')), segmented,
        h('span', { class: 'field-help' }, t('knowledge.datenbankenUeberPersonenNutzt'))),
      personBox,
      h('div', { class: 'form-grid' },
        field(t('knowledge.stichwoerterOptional'), keywords, t('knowledge.faelltEinesImChat')),
        h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('knowledge.imChatVerwenden')), scope, scopeHelp)),
      h('label', { class: 'check-row' }, autoFile, h('span', {}, h('strong', {}, t('knowledge.vonGisErstellteDokumente')),
        h('small', {}, t('knowledge.gehtEsImChat')))),
      h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('knowledge.werDarfDarinSuchen')), boxes,
        h('span', { class: 'field-help' }, t('knowledge.administratorenHabenImmerZugriff'))),
      indexing.el,
      kb ? null : h('p', { class: 'note' }, icon('lock', 14), t('knowledge.esWirdEineEigene'))),
    actions: [{ label: t('common.cancel') }, {
      label: kb ? t('common.save') : t('knowledge.anlegen'), kind: 'primary',
      run: async () => {
        const person = kind.value === 'person';
        const body = {
          name: name.value, description: description.value,
          roles: ['admin', ...boxes.map((b) => b.querySelector('input')).filter((i) => i.checked).map((i) => i.value)],
          persons: person ? terms(persons.value) : [], keywords: terms(keywords.value), scope: scope.value,
          auto_file: autoFile.checked,
        };
        if (contacts.length) body.contact_ids = person ? picker.value() : [];
        let saved;
        if (kb) {
          const changed = indexing.value() !== (kb.indexing || 'api')
            || (indexing.value() === 'lokal' && indexing.model() && indexing.model() !== kb.embed_model);
          if (changed && kb.documents !== 0 && !await confirmDialog(t('knowledge.neuIndexieren'),
            t('knowledge.wirdIndexiertDafuerLiest', { name: kb.name, v2: indexing.value() === 'lokal' ? t('knowledge.nurNochLokalMit', { model: indexing.model() }) : t('knowledge.wiederUeberDieAPI'), v3: kb.documents ? t('knowledge.alleDokumente', { documents: kb.documents }) : t('knowledge.alleDokumente2') }), t('knowledge.neuIndexieren2'))) return false;
          saved = await patch(`/kb/${kb.id}`, body);
          if (changed) {
            const r = await api(`/kb/${kb.id}/indexierung`, { method: 'PUT', body: { indexing: indexing.value(), embed_model: indexing.model() } });
            saved = r.kb;
            toast(r.reindexing ? t('knowledge.umgestelltDokumenteWerdenNeu', { reindexing: r.reindexing }) : t('knowledge.umgestellt'));
          } else toast(t('knowledge.gespeichert'));
        } else {
          saved = await post('/kb', { ...body, indexing: indexing.value(), embed_model: indexing.model() });
          toast(t('knowledge.wissensdatenbankAngelegt'));
        }
        onSaved(saved);
      },
    }],
  });
}

/** Für Nicht-Administratoren: eigene Kontakte an eine Datenbank knüpfen. */
async function contactsDialog(kb, onSaved) {
  const contacts = await loadContacts();
  if (!contacts.length) { toast(t('knowledge.keineWhatsAppKontakteVorhanden'), 'error'); return; }
  const picker = contactPicker(contacts, (kb.contacts || []).map((c) => c.id));
  modal({
    title: t('knowledge.kontakteFuer', { name: kb.name }),
    body: h('div', { class: 'form' }, h('p', { class: 'muted small' }, t('knowledge.gisNimmtDieseDatenbank')), picker.el),
    actions: [{ label: t('common.cancel') }, {
      label: t('common.save'), kind: 'primary',
      run: async () => { await api(`/kb/${kb.id}/contacts`, { method: 'PUT', body: { contact_ids: picker.value() } }); toast(t('knowledge.gespeichert')); onSaved(); },
    }],
  });
}

/** Wem/wofür eine Datenbank gehört – als Schlagwörter. */
function routingTags(kb) {
  const people = [...new Set([...(kb.persons || []), ...(kb.contacts || []).map((c) => c.name)])];
  return [
    kb.indexing === 'lokal' ? h('span', { class: 'tag local', title: t('knowledge.nurLokalIndexiertGeht', { embed_model: kb.embed_model }) }, icon('lock', 12), t('knowledge.nurLokal2')) : null,
    people.length ? h('span', { class: 'tag person' }, icon('user', 12), `zu ${people.join(', ')}`) : null,
    (kb.keywords || []).length ? h('span', { class: 'tag' }, icon('search', 12), kb.keywords.slice(0, 4).join(', ')) : null,
    kb.scope === 'passend' ? h('span', { class: 'tag' }, t('knowledge.nurBeiTreffer2')) : null,
    kb.scope === 'immer' && people.length ? h('span', { class: 'tag' }, t('knowledge.scopeAlways')) : null,
    kb.created ? h('span', { class: 'tag aegis' }, icon('spark', 12), t('knowledge.vonGis', { created: kb.created })) : null,
  ];
}

/** „Welche Datenbank nimmt Ægis?“ – Probe ohne Gespräch. */
function routePanel() {
  const input = h('input', { type: 'text', placeholder: t('knowledge.zBWasHat'), 'aria-label': t('knowledge.probefrage') });
  const out = h('div', { class: 'route-out' });
  const run = async () => {
    if (!input.value.trim()) { clear(out); return; }
    try {
      const r = await post('/kb/route', { text: input.value });
      clear(out,
        r.focus.length ? h('p', {}, icon('user', 14), t('knowledge.erkannt'), r.focus.map((f) => h('strong', { class: 'tag person' }, f.name))) : null,
        r.topics.length ? h('p', {}, icon('search', 14), t('knowledge.stichwort'), r.topics.map((topic) => h('strong', { class: 'tag' }, topic.name))) : null,
        h('div', { class: 'route-cols' },
          h('div', {}, h('h4', {}, icon('check', 13), t('knowledge.gisSuchtIn')), r.used.length ? h('ul', { class: 'route-list ok' }, r.used.map((u) => h('li', {}, h('strong', {}, u.name), h('small', {}, u.why)))) : h('p', { class: 'muted small' }, t('knowledge.keinerDatenbank'))),
          h('div', {}, h('h4', {}, icon('x', 13), t('knowledge.bleibtAussenVor')), r.excluded.length ? h('ul', { class: 'route-list off' }, r.excluded.map((e) => h('li', {}, h('strong', {}, e.name), h('small', {}, e.why)))) : h('p', { class: 'muted small' }, '–'))),
        r.file_kb ? h('p', { class: 'muted small' }, icon('spark', 13), t('knowledge.erstellteDokumenteLandenIn', { name: r.file_kb.name })) : null);
    } catch (error) { clear(out, h('p', { class: 'form-error small' }, error.message)); }
  };
  let timer = null;
  input.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(run, 250); });
  return h('section', { class: 'panel glass route-panel' },
    h('h2', {}, icon('layers', 18), t('knowledge.welcheDatenbankNimmtGis')),
    h('p', { class: 'muted small' }, t('knowledge.vorJederAntwortWaehlt')),
    input, out);
}

/** Zuletzt von Ægis erstellte Dokumente – über alle Datenbanken. */
async function createdPanel() {
  let docs = [];
  try { docs = (await get('/kb/created')).documents; } catch { return null; }
  if (!docs.length) return null;
  return h('section', { class: 'panel glass created-panel' },
    h('h2', {}, icon('spark', 18), t('knowledge.vonGisErstellt')),
    h('ul', { class: 'created-list' }, docs.slice(0, 8).map((d) => h('li', {},
      h(d.status === 'indexiert' ? 'a' : 'span', { class: 'doc-link', href: d.status === 'indexiert' ? `#/quelle/${d.kb_id}/${d.doc_id}?seite=1` : null },
        icon('file', 15), h('span', {}, d.filename.replace(/^Von Ægis\//, ''))),
      h('a', { class: 'tag', href: `#/wissen/${d.kb_id}?von=aegis` }, icon('book', 12), d.kb_name),
      d.source?.chat && d.source?.conversation_id ? h('a', { class: 'muted small', href: `#/chat/${d.source.conversation_id}` }, t('knowledge.aus', { chat: d.source.chat })) : null,
      h('small', { class: 'muted' }, dateTime(d.created_at))))));
}

// --- Suche ------------------------------------------------------------------
const MODES = lazy(() => [
  { id: 'hybrid', label: t('knowledge.intelligent'), help: t('knowledge.findetAuchSinngemaessPassende') },
  { id: 'stichwort', label: t('knowledge.stichwort2'), help: t('knowledge.nurStellenDieDie') },
  { id: 'exakt', label: t('knowledge.genauerWortlaut'), help: t('knowledge.genauDieseWortfolge') },
]);
const TYPES = lazy(() => [
  { id: 'pdf', label: 'PDF', ext: ['.pdf'] },
  { id: 'word', label: t('knowledge.word'), ext: ['.docx'] },
  { id: 'excel', label: t('knowledge.excelCSV'), ext: ['.xlsx', '.csv'] },
  { id: 'text', label: t('knowledge.text'), ext: ['.txt', '.md', '.markdown', '.log', '.json', '.xml', '.yaml', '.yml', '.rst'] },
  { id: 'web', label: 'HTML', ext: ['.html', '.htm'] },
  { id: 'bild', label: t('knowledge.bilder'), ext: ['.png', '.jpg', '.jpeg', '.webp', '.tif', '.tiff', '.bmp', '.gif', '.heic', '.heif', '.avif'] },
]);
const ACCEPT = () => ['.zip', ...TYPES.flatMap((type) => type.ext)].join(',');
const ext = (name) => { const m = /\.[^./]+$/.exec(name.toLowerCase()); return m ? m[0] : ''; };
const typeOf = (name) => (TYPES.find((type) => type.ext.includes(ext(name))) || TYPES[3]).id;
/** „Handbuch.zip/Kapitel/a.txt“ → „Handbuch.zip“ */
export const archiveOf = (name) => { const head = name.split('/')[0]; return name.includes('/') && head.toLowerCase().endsWith('.zip') ? head : null; };

const escapeRe = (text) => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
function termRegex(terms, exact = false) {
  const parts = (terms || []).filter(Boolean).map((term) => escapeRe(term).replace(/\s+/g, '\\s+')).sort((a, b) => b.length - a.length);
  if (!parts.length) return null;
  return new RegExp(`(?:${parts.join('|')})${exact ? '' : '[\\p{L}\\p{N}]*'}`, 'giu');
}
/** Hebt Suchbegriffe hervor – baut DOM-Knoten, nie HTML aus Nutzertext. */
export function highlight(text, terms, exact = false) {
  const re = termRegex(terms, exact);
  if (!re) return text;
  const out = [];
  let last = 0;
  for (const m of text.matchAll(re)) {
    if (!m[0]) continue;
    if (m.index > last) out.push(text.slice(last, m.index));
    out.push(h('mark', {}, m[0]));
    last = m.index + m[0].length;
  }
  out.push(text.slice(last));
  return out;
}
/** Ausschnitt rund um die erste Fundstelle. */
function excerpt(text, terms, exact, max = 340) {
  if (text.length <= max) return text;
  const re = termRegex(terms, exact);
  const m = re ? re.exec(text) : null;
  if (!m || m.index < 120) return `${text.slice(0, max).trimEnd()} …`;
  let start = text.indexOf(' ', m.index - 110) + 1;
  if (start <= 0 || start > m.index) start = m.index;
  const end = start + max;
  return `… ${text.slice(start, end).trim()}${end < text.length ? ' …' : ''}`;
}

/**
 * Suchmaske mit Modus, Dateiart, Datenbank- und Archivfilter.
 * kbId gesetzt: Suche nur in dieser Datenbank, sonst über alle freigegebenen.
 */
function searchPanel({ kbId = null, databases = [], initial = {}, onSearch = null }) {
  const st = { q: initial.q || '', mode: MODES.some((m) => m.id === initial.mode) ? initial.mode : 'hybrid', kb: initial.kb || '', archive: '', types: new Set(), topK: kbId ? 8 : 10 };
  const query = h('input', { type: 'search', value: st.q, 'aria-label': t('knowledge.suchbegriff'), placeholder: kbId ? t('knowledge.inDieserWissensdatenbankSuchen') : t('knowledge.imGesamtenFirmenwissenSuchen') });
  const results = h('div', { class: 'search-results', 'aria-live': 'polite' });
  const modeBox = h('div', { class: 'segmented', role: 'radiogroup', 'aria-label': t('knowledge.suchmodus') });
  const drawModes = () => clear(modeBox, MODES.map((m) => h('button', {
    type: 'button', role: 'radio', title: m.help, 'aria-checked': String(m.id === st.mode), class: m.id === st.mode ? 'active' : '',
    onClick: () => { st.mode = m.id; drawModes(); if (query.value.trim()) run(); },
  }, m.label)));
  drawModes();
  const typeBox = h('div', { class: 'filter-chips', role: 'group', 'aria-label': t('knowledge.dateiart') }, TYPES.map((type) => {
    const button = h('button', {
      type: 'button', class: 'filter-chip', 'aria-pressed': 'false',
      onClick: () => {
        if (st.types.has(type.id)) st.types.delete(type.id); else st.types.add(type.id);
        button.setAttribute('aria-pressed', String(st.types.has(type.id)));
        if (query.value.trim()) run();
      },
    }, type.label);
    return button;
  }));
  const kbSelect = !kbId && databases.length > 1 ? h('select', {
    class: 'filter-select', 'aria-label': t('knowledge.wissensdatenbank'),
    onChange: () => { st.kb = kbSelect.value; if (query.value.trim()) run(); },
  }, h('option', { value: '' }, t('knowledge.alleWissensdatenbanken')), databases.map((kb) => h('option', { value: kb.id, selected: kb.id === st.kb }, kb.name))) : null;
  const archiveSelect = h('select', {
    class: 'filter-select', 'aria-label': t('knowledge.zipArchiv'), hidden: true,
    onChange: () => { st.archive = archiveSelect.value; if (query.value.trim()) run(); },
  });

  const run = async (more = false) => {
    st.q = query.value.trim();
    if (!st.q) return;
    if (!more) st.topK = kbId ? 8 : 10;
    onSearch?.(st);
    if (!more) clear(results, h('p', { class: 'muted' }, h('span', { class: 'spinner' }), t('knowledge.suche')));
    const body = { query: st.q, mode: st.mode, types: [...st.types], top_k: st.topK, archive: st.archive || null };
    if (!kbId) body.kb_ids = st.kb ? [st.kb] : [];
    try {
      const found = await post(kbId ? `/kb/${kbId}/search` : '/kb/search', body);
      const exact = found.mode === 'exakt';
      const shownDocs = new Set(found.hits.map((hit) => `${hit.kb_id}/${hit.doc_id}`));
      const files = (found.documents || []).filter((d) => !shownDocs.has(`${d.kb_id}/${d.doc_id}`));
      const kbs = new Set(found.hits.map((hit) => hit.kb_name));
      const summary = found.hits.length
        ? tn('knowledge.fundstelle', found.hits.length, { v3: kbId ? '' : tn('knowledge.inWissensdatenbank', kbs.size) })
        : t('knowledge.keineFundstellenImText');
      clear(results,
        h('p', { class: 'search-summary muted small' }, summary, files.length ? tn('knowledge.passendeDateiname', files.length) : '',
          ` · ${MODES.find((m) => m.id === found.mode)?.label}`, found.reranked ? ` · ${t('rerank.sorted')}` : '', !kbId && found.searched.length ? t('knowledge.durchsucht', { searched: found.searched.join(', ') }) : ''),
        found.notes.map((note) => h('p', { class: 'note' }, icon('alert', 14), note)),
        files.length ? h('div', { class: 'file-hits' }, h('h3', { class: 'small-head' }, t('knowledge.passendeDateien')),
          files.map((doc) => h(doc.status === 'indexiert' ? 'a' : 'span', { class: 'file-hit', href: doc.status === 'indexiert' ? `#/quelle/${doc.kb_id}/${doc.doc_id}?seite=1` : null },
            icon(doc.archive ? 'folder' : 'file', 15), h('span', {}, highlight(doc.filename, found.terms, exact)),
            kbId ? null : h('small', { class: 'muted' }, doc.kb_name)))) : null,
        found.hits.map((hit, index) => h('a', { class: 'hit glass', href: `${hit.url.replace(/^.*#/, '#')}&such=${encodeURIComponent(st.q)}` },
          h('span', { class: 'source-n' }, index + 1),
          h('div', {},
            h('strong', {}, hit.title),
            h('div', { class: 'hit-meta' },
              h('span', {}, `${hit.paged ? t('knowledge.seite') : t('knowledge.abschnitt')} ${hit.page}`),
              kbId ? null : h('span', { class: 'tag' }, icon('book', 12), hit.kb_name),
              hit.archive ? h('span', { class: 'tag' }, icon('folder', 12), hit.archive) : null),
            h('p', {}, highlight(excerpt(hit.text, found.terms, exact), found.terms, exact))),
          h('span', { class: 'ctx-flag' }, hit.score !== null ? `${Math.round(hit.score * 100)} %` : t('knowledge.stichwort2')))),
        !found.hits.length && !files.length ? h('div', { class: 'empty-search' }, icon('search', 22),
          h('p', {}, t('knowledge.zuWurdeNichtsGefunden', { q: st.q })),
          h('p', { class: 'muted small' }, st.mode === 'exakt' ? t('knowledge.tippMitIntelligentFindet') : st.types.size ? t('knowledge.tippFilterFuerDie') : t('knowledge.tippAndereBegriffeOder'))) : null,
        found.hits.length >= st.topK && st.topK < 50 ? h('button', {
          class: 'btn', type: 'button', onClick: () => { st.topK = Math.min(50, st.topK + 10); run(true); },
        }, t('knowledge.mehrFundstellenAnzeigen')) : null);
    } catch (error) { clear(results, h('p', { class: 'form-error' }, error.message)); }
  };

  const el = h('section', { class: 'panel glass search-panel' },
    h('h2', {}, kbId ? t('knowledge.inDieserDatenbankSuchen') : t('knowledge.firmenwissenDurchsuchen')),
    h('form', { class: 'search-form', role: 'search', onSubmit: (event) => { event.preventDefault(); run(); } },
      query, h('button', { class: 'btn primary', type: 'submit' }, icon('search', 16), t('knowledge.suchen'))),
    h('div', { class: 'search-filters' }, modeBox, kbSelect, archiveSelect, typeBox),
    results);
  return {
    el, run, input: query,
    setArchives(names) {
      archiveSelect.hidden = !names.length;
      if (!names.includes(st.archive)) st.archive = '';
      clear(archiveSelect, h('option', { value: '' }, t('knowledge.alleDateien')), names.map((name) => h('option', { value: name, selected: name === st.archive }, t('knowledge.nurAus', { name }))));
    },
  };
}

async function renderList(main, query) {
  const kbs = await get('/kb');
  const search = kbs.length ? searchPanel({
    databases: kbs, initial: { q: query?.get('q') || '', mode: query?.get('modus') || 'hybrid', kb: query?.get('db') || '' },
    onSearch: (st) => {
      const params = new URLSearchParams({ q: st.q });
      if (st.mode !== 'hybrid') params.set('modus', st.mode);
      if (st.kb) params.set('db', st.kb);
      history.replaceState(null, '', `#/wissen?${params}`);
    },
  }) : null;
  const created = kbs.length ? await createdPanel() : null;
  clear(main, h('div', { class: 'page' },
    h('header', { class: 'page-head' },
      h('div', {}, h('h1', {}, t('knowledge.wissen')), h('p', { class: 'muted' }, t('knowledge.jedeWissensdatenbankIstEine'))),
      isAdmin() ? h('button', { class: 'btn primary', type: 'button', onClick: () => kbForm(null, (kb) => navigate(`#/wissen/${kb.id}`)) }, icon('plus', 16), t('knowledge.neueWissensdatenbank')) : null),
    search?.el,
    kbs.length > 1 ? routePanel() : null,
    created,
    kbs.length ? h('div', { class: 'card-grid' }, kbs.map((kb) => h('a', { class: 'card glass kb-card', href: `#/wissen/${kb.id}` },
      h('div', { class: 'kb-icon' }, icon((kb.persons?.length || kb.contacts?.length) ? 'user' : 'book', 22)),
      h('h2', {}, kb.name), h('p', { class: 'muted' }, kb.description || t('knowledge.keineBeschreibung')),
      h('div', { class: 'stats' },
        h('span', {}, h('b', {}, num(kb.documents)), t('knowledge.dokumente')), h('span', {}, h('b', {}, num(kb.chunks)), t('knowledge.abschnitte')), h('span', {}, bytes(kb.bytes))),
      h('div', { class: 'tag-cloud' }, kb.roles.filter((r) => r !== 'admin').map((r) => h('span', { class: 'tag' }, ROLE_LABELS[r])),
        kb.roles.length === 1 ? h('span', { class: 'tag' }, t('knowledge.nurAdministratoren')) : null,
        kb.pending ? h('span', { class: 'tag pending' }, t('knowledge.inArbeit', { pending: kb.pending })) : null),
      h('div', { class: 'tag-cloud' }, routingTags(kb)))))
      : h('div', { class: 'empty glass' }, icon('book', 30), h('h2', {}, t('knowledge.nochKeineWissensdatenbank')),
        h('p', { class: 'muted' }, isAdmin() ? t('knowledge.legenSieEineAn') : t('knowledge.fuerIhreRolleIst')))));
  if (search && search.input.value.trim()) await search.run();
}

async function renderDetail(main, kbId, query) {
  let timer = null;
  let kb = null;
  let documents = [];
  const filter = { text: '', type: '', archive: '', aegis: query?.get('von') === 'aegis' };
  const head = h('div');
  const report = h('div');
  const docsPanel = h('section', { class: 'panel glass' });
  const docsTitle = h('h2');
  const docsToolbar = h('div', { class: 'doc-toolbar' });
  const docsBody = h('div');
  const search = searchPanel({ kbId });
  docsPanel.append(docsTitle, docsToolbar, docsBody);

  const showReport = (results) => {
    const skipped = results.filter((r) => !r.ok);
    const archives = [...new Set(results.filter((r) => r.archive).map((r) => r.archive))];
    if (!archives.length || !skipped.length) { clear(report); return; }
    clear(report, h('section', { class: 'panel glass upload-report' },
      h('div', { class: 'row between' }, h('h2', {}, icon('folder', 18), t('knowledge.entpackt', { archives: archives.join(', ') })),
        h('button', { class: 'icon-btn', type: 'button', title: t('knowledge.hinweisSchliessen'), onClick: () => clear(report) }, icon('x', 16))),
      h('p', { class: 'muted small' }, t('knowledge.dateienUebernommenUebersprungen', { filterCount: results.filter((r) => r.ok).length, skippedCount: skipped.length })),
      h('ul', { class: 'skip-list' }, skipped.slice(0, 50).map((r) => h('li', {}, h('span', {}, r.filename), h('small', { class: 'muted' }, r.error))),
        skipped.length > 50 ? h('li', { class: 'muted' }, t('knowledge.undWeitere', { v1: skipped.length - 50 })) : null)));
  };

  const upload = async (files) => {
    if (!files.length) return;
    const form = new FormData();
    files.forEach((file) => form.append('files', file));
    toast(files.some((f) => f.name.toLowerCase().endsWith('.zip')) ? t('knowledge.archivWirdHochgeladenUnd') : t('knowledge.wirdHochgeladen'));
    try {
      const { results } = await api(`/kb/${kbId}/documents`, { method: 'POST', form });
      const loose = results.filter((r) => !r.archive);
      loose.filter((r) => !r.ok).forEach((r) => toast(`${r.filename}: ${r.error}`, 'error'));
      const byArchive = {};
      results.filter((r) => r.archive).forEach((r) => { (byArchive[r.archive] ||= []).push(r); });
      for (const [name, items] of Object.entries(byArchive)) {
        const ok = items.filter((r) => r.ok).length;
        const skipped = items.length - ok;
        if (ok) toast(`${name}: ${tn('knowledge.filesIndexed', ok)}${skipped ? t('knowledge.uebersprungen', { skipped }) : ''}.`);
        else toast(`${name}: ${items[0].error}`, 'error');
      }
      const ok = loose.filter((r) => r.ok).length;
      if (ok) toast(`${tn('knowledge.filesIndexed', ok)}.`);
      showReport(results);
    } catch (error) { toast(error.message, 'error'); }
    draw();
  };

  const input = h('input', { type: 'file', multiple: true, hidden: true, accept: ACCEPT(), onChange: () => { upload([...input.files]); input.value = ''; } });
  const drop = isAdmin() ? h('div', {
    class: 'dropzone glass', tabindex: '0', role: 'button',
    onClick: () => input.click(),
    onKeydown: (event) => { if (event.key === 'Enter' || event.key === ' ') input.click(); },
    onDragover: (event) => { event.preventDefault(); drop.classList.add('over'); },
    onDragleave: () => drop.classList.remove('over'),
    onDrop: (event) => { event.preventDefault(); drop.classList.remove('over'); upload([...event.dataTransfer.files]); },
  }, icon('upload', 26), h('strong', {}, t('knowledge.dateienOderZIPArchive')),
  h('span', { class: 'muted' }, t('knowledge.pdfWordExcelCSV')), input) : null;

  const drawHead = () => clear(head,
    h('header', { class: 'page-head' },
      h('div', {}, h('h1', {}, kb.name), h('p', { class: 'muted' }, kb.description || t('knowledge.keineBeschreibung')),
        h('div', { class: 'tag-cloud' },
          h('span', { class: 'tag' }, icon('lock', 12), 'AES-256'),
          h('span', { class: 'tag' }, kb.indexing === 'lokal' ? t('knowledge.lokalIndexiert', { embed_model: kb.embed_model }) : t('knowledge.embeddingsUeberAPI', { embed_model: kb.embed_model })),
          kb.roles.filter((r) => r !== 'admin').map((r) => h('span', { class: 'tag' }, ROLE_LABELS[r])), routingTags(kb))),
      !isAdmin() ? h('div', { class: 'row' }, h('button', { class: 'btn', type: 'button', onClick: () => contactsDialog(kb, draw) }, icon('user', 16), t('knowledge.kontakteVerknuepfen'))) : null,
      isAdmin() ? h('div', { class: 'row' },
        h('button', { class: 'btn', type: 'button', onClick: () => kbForm(kb, draw) }, icon('edit', 16), t('knowledge.bearbeiten')),
        h('a', { class: 'btn', href: `#/wissen/${kbId}/suchqualitaet` }, icon('target', 16), t('quality.title')),
        h('button', {
          class: 'btn', type: 'button', title: t('knowledge.mitDemAktuellEingestellten'),
          onClick: async () => { await post(`/kb/${kbId}/reindex`); toast(t('knowledge.neuindexierungGestartet')); draw(); },
        }, icon('refresh', 16), t('knowledge.neuIndexieren2')),
        h('button', {
          class: 'btn danger', type: 'button',
          onClick: async () => {
            if (!await confirmDialog(t('knowledge.wissensdatenbankLoeschen'), t('knowledge.wirdMitAllenDokumenten', { name: kb.name, documentsCount: documents.length }))) return;
            await del(`/kb/${kbId}`);
            toast(t('knowledge.wissensdatenbankGeloescht'));
            navigate('#/wissen');
          },
        }, icon('trash', 16), t('common.delete'))) : null));

  const filterInput = h('input', { type: 'search', class: 'doc-filter', placeholder: t('knowledge.dateienFiltern'), 'aria-label': t('knowledge.dateienFiltern2'), onInput: () => { filter.text = filterInput.value; drawDocs(); } });
  const typeSelect = h('select', { class: 'filter-select', 'aria-label': t('knowledge.dokumenteNachDateiartFiltern'), onChange: () => { filter.type = typeSelect.value; drawDocs(); } },
    h('option', { value: '' }, t('knowledge.alleDateiarten')), TYPES.map((type) => h('option', { value: type.id }, type.label)));
  const archiveChips = h('div', { class: 'filter-chips' });
  const aegisChip = h('button', {
    type: 'button', class: 'filter-chip aegis-chip', title: t('knowledge.nurDokumenteZeigenDie'),
    onClick: () => { filter.aegis = !filter.aegis; history.replaceState(null, '', `#/wissen/${kbId}${filter.aegis ? '?von=aegis' : ''}`); drawDocs(); },
  });
  docsToolbar.append(filterInput, typeSelect, aegisChip, archiveChips);

  const drawDocs = () => {
    const archives = {};
    documents.forEach((doc) => { const a = archiveOf(doc.filename); if (a) archives[a] = (archives[a] || 0) + 1; });
    if (filter.archive && !archives[filter.archive]) filter.archive = '';
    search.setArchives(Object.keys(archives));
    clear(archiveChips, Object.entries(archives).map(([name, count]) => h('span', { class: `filter-chip archive ${filter.archive === name ? 'on' : ''}` },
      h('button', {
        type: 'button', class: 'chip-main', 'aria-pressed': String(filter.archive === name), title: t('knowledge.nurDateienAusZeigen', { name }),
        onClick: () => { filter.archive = filter.archive === name ? '' : name; drawDocs(); },
      }, icon('folder', 13), name, h('b', {}, count)),
      isAdmin() ? h('button', {
        type: 'button', class: 'chip-x', title: t('knowledge.alleDateienAusEntfernen', { count, name }),
        onClick: async () => {
          if (!await confirmDialog(t('knowledge.archivEntfernen'), t('knowledge.alleDateienAusWerden', { count, name }))) return;
          await api(`/kb/${kbId}/archives?name=${encodeURIComponent(name)}`, { method: 'DELETE' });
          toast(`${name} entfernt.`);
          draw();
        },
      }, icon('x', 13)) : null)));
    const createdCount = documents.filter((doc) => doc.origin === 'aegis').length;
    if (!createdCount) filter.aegis = false;
    aegisChip.hidden = !createdCount;
    aegisChip.setAttribute('aria-pressed', String(filter.aegis));
    aegisChip.classList.toggle('on', filter.aegis);
    clear(aegisChip, icon('spark', 13), t('knowledge.vonGisErstellt'), h('b', {}, createdCount));
    docsToolbar.hidden = documents.length < 2 && !Object.keys(archives).length && !createdCount;
    const words = filter.text.toLowerCase().split(/\s+/).filter(Boolean);
    const shown = documents.filter((doc) => (!filter.type || typeOf(doc.filename) === filter.type)
      && (!filter.aegis || doc.origin === 'aegis')
      && (!filter.archive || archiveOf(doc.filename) === filter.archive)
      && words.every((w) => doc.filename.toLowerCase().includes(w)));
    clear(docsTitle, shown.length === documents.length ? t('knowledge.dokumente2', { documentsCount: documents.length }) : t('knowledge.dokumenteVon', { shownCount: shown.length, documentsCount: documents.length }));
    const nameCell = (doc) => {
      const archive = archiveOf(doc.filename);
      const label = archive ? [h('span', { class: 'doc-path' }, doc.filename.slice(0, doc.filename.lastIndexOf('/') + 1)), doc.filename.slice(doc.filename.lastIndexOf('/') + 1)] : doc.filename;
      const text = words.length ? highlight(doc.filename, words, true) : label;
      return doc.status === 'indexiert'
        ? h('a', { class: 'doc-link', href: `#/quelle/${kbId}/${doc.id}?seite=1` }, icon(archive ? 'folder' : 'file', 16), h('span', {}, text))
        : h('span', { class: 'doc-link' }, icon(archive ? 'folder' : 'file', 16), h('span', {}, text));
    };
    clear(docsBody, !documents.length ? h('p', { class: 'muted' }, t('knowledge.nochKeineDokumente'))
      : !shown.length ? h('p', { class: 'muted' }, t('knowledge.keineDateiPasstZum'))
        : h('div', { class: 'table-wrap' }, h('table', { class: 'data' },
          h('thead', {}, h('tr', {}, h('th', {}, t('knowledge.datei')), h('th', {}, t('knowledge.status')), h('th', { class: 'n' }, t('knowledge.seiten')), h('th', { class: 'n' }, t('knowledge.abschnitte2')), h('th', { class: 'n' }, t('knowledge.groesse')), h('th', {}, t('knowledge.hochgeladen')), h('th', {}))),
          h('tbody', {}, shown.slice(0, 500).map((doc) => {
            const [label, cls] = STATUS[doc.status] || [doc.status, ''];
            return h('tr', {},
              h('td', {}, nameCell(doc), doc.error ? h('div', { class: 'form-error small' }, doc.error) : null,
                doc.origin === 'aegis' ? h('div', { class: 'doc-origin small' }, h('span', { class: 'badge aegis' }, icon('spark', 11), 'Ægis'),
                  doc.source?.conversation_id ? h('a', { href: `#/chat/${doc.source.conversation_id}` }, t('knowledge.ausDemChat', { v1: doc.source.chat || t('knowledge.gespraech') })) : null) : null),
              h('td', {}, h('span', { class: `badge ${cls}` }, cls === 'pending' ? h('span', { class: 'spinner' }) : null, label),
                doc.ocr ? h('span', { class: 'badge' }, 'OCR') : null),
              h('td', { class: 'n' }, doc.pages || '–'), h('td', { class: 'n' }, doc.chunk_count || '–'),
              h('td', { class: 'n' }, bytes(doc.size)), h('td', {}, dateTime(doc.created_at)),
              h('td', { class: 'actions' }, isAdmin() ? [
                doc.status === 'fehler' ? h('button', { class: 'icon-btn', type: 'button', title: t('common.retry'), onClick: async () => { await post(`/kb/${kbId}/documents/${doc.id}/reindex`); draw(); } }, icon('refresh', 16)) : null,
                h('button', {
                  class: 'icon-btn', type: 'button', title: t('knowledge.dokumentLoeschen'),
                  onClick: async () => {
                    if (!await confirmDialog(t('knowledge.dokumentLoeschen2'), t('knowledge.wirdAusDemFirmenwissen', { filename: doc.filename }))) return;
                    await del(`/kb/${kbId}/documents/${doc.id}`);
                    draw();
                  },
                }, icon('trash', 16))] : null));
          }))), shown.length > 500 ? h('p', { class: 'muted small' }, t('knowledge.dieErsten500Von', { shownCount: shown.length })) : null));
  };

  const draw = async () => {
    clearTimeout(timer);
    if (!body.isConnected) return;
    ({ kb, documents } = await get(`/kb/${kbId}/documents`));
    drawHead();
    drawDocs();
    if (documents.some((doc) => ['wartet', 'verarbeitet'].includes(doc.status))) timer = setTimeout(() => whenDropdownsClosed(draw), 1200);
  };

  const body = h('div', { class: 'page' },
    h('a', { class: 'back', href: '#/wissen' }, icon('chevron', 14), t('knowledge.alleWissensdatenbanken')),
    head, drop, report, docsPanel, search.el);
  clear(main, body);
  await draw();
}

export async function renderKnowledge(main, kbId, query) {
  if (kbId) await renderDetail(main, kbId, query);
  else await renderList(main, query);
}

/** Quellenansicht: zeigt die zitierte Textstelle im Zusammenhang der Seite und verlinkt das Original. */
export async function renderSource(main, kbId, docId, query) {
  const page = Number(query.get('seite') || 1);
  const chunkId = Number(query.get('abschnitt') || 0);
  const term = query.get('such') || '';
  const data = await get(`/kb/${kbId}/documents/${docId}?page=${page}`);
  const doc = data.document;
  const unit = doc.paged ? t('knowledge.seite') : t('knowledge.abschnitt');
  const original = `${data.file_url}${doc.paged ? `#page=${page}` : ''}`;
  const isPdf = doc.mime === 'application/pdf';
  const suffix = term ? `&such=${encodeURIComponent(term)}` : '';
  const pager = (target, label, disabled) => (disabled ? h('span', { class: 'btn disabled' }, label)
    : h('a', { class: 'btn', href: `#/quelle/${kbId}/${docId}?seite=${target}${suffix}` }, label));

  let terms = term ? term.toLowerCase().match(/[\p{L}\p{N}]+/gu) || [] : [];
  const chunkBox = h('div');
  const drawChunks = () => clear(chunkBox, data.chunks.length ? data.chunks.map((chunk) => h('div', { class: `chunk ${chunk.id === chunkId ? 'hit' : ''}`, id: `chunk-${chunk.id}` },
    chunk.id === chunkId ? h('span', { class: 'badge ok' }, t('knowledge.zitiertePassage')) : null, h('p', {}, highlight(chunk.text, terms))))
    : h('p', { class: 'muted' }, t('knowledge.aufDieserWurdeKein', { unit })));
  drawChunks();

  const findInput = h('input', { type: 'search', value: term, placeholder: t('knowledge.imDokumentSuchen', {  }), 'aria-label': t('knowledge.imDokumentSuchen2') });
  const findResults = h('div', { class: 'find-results' });
  const find = async () => {
    const q = findInput.value.trim();
    if (!q) { clear(findResults); terms = []; drawChunks(); return; }
    try {
      const found = await get(`/kb/${kbId}/documents/${docId}/find?q=${encodeURIComponent(q)}`);
      terms = found.terms;
      drawChunks();
      const counts = {};
      found.matches.forEach((m) => { counts[m.page] = (counts[m.page] || 0) + 1; });
      const pages = Object.keys(counts).map(Number).sort((a, b) => a - b);
      const link = (p) => `#/quelle/${kbId}/${docId}?seite=${p}&such=${encodeURIComponent(q)}`;
      clear(findResults, pages.length
        ? [h('span', { class: 'muted small' }, tn('knowledge.fundstelleAuf', found.matches.length, { pagesCount: pages.length, v4: pages.length === 1 ? unit : (doc.paged ? t('knowledge.seiten') : t('knowledge.abschnitten')) })),
          pages.slice(0, 60).map((p) => h('a', { class: `filter-chip ${p === page ? 'on' : ''}`, href: link(p), 'aria-current': p === page ? 'page' : null }, `${unit} ${p}`, counts[p] > 1 ? h('b', {}, counts[p]) : null))]
        : h('span', { class: 'muted small' }, t('knowledge.kommtInDiesemDokument', { q })));
    } catch (error) { clear(findResults, h('span', { class: 'form-error small' }, error.message)); }
  };

  clear(main, h('div', { class: 'page source-page' },
    h('a', { class: 'back', href: `#/wissen/${kbId}` }, icon('chevron', 14), data.kb.name),
    h('header', { class: 'page-head' },
      h('div', {}, h('h1', {}, doc.filename), h('p', { class: 'muted' }, t('knowledge.vonText', { unit, page, pages: doc.pages, name: data.kb.name, v5: doc.ocr ? t('knowledge.perOCRGelesen') : '' }))),
      h('div', { class: 'row' }, pager(page - 1, t('knowledge.zurueck'), page <= 1), pager(page + 1, t('knowledge.weiter'), page >= doc.pages),
        h('a', { class: 'btn primary', href: original, target: '_blank', rel: 'noopener' }, icon('external', 16), t('knowledge.originaldateiOeffnen')))),
    h('section', { class: 'panel glass find-panel' },
      h('form', { class: 'search-form', role: 'search', onSubmit: (event) => { event.preventDefault(); find(); } },
        findInput, h('button', { class: 'btn', type: 'submit' }, icon('search', 16), t('knowledge.finden'))),
      findResults),
    h('div', { class: `source-split ${isPdf ? '' : 'single'}` },
      h('section', { class: 'panel glass' },
        h('h2', {}, t('knowledge.indexierterText')),
        h('p', { class: 'muted small' }, t('knowledge.soLiegtDieStelle')),
        chunkBox),
      isPdf ? h('section', { class: 'panel glass pdf-panel' }, h('h2', {}, t('knowledge.original')),
        h('iframe', { src: original, title: t('knowledge.original2', { filename: doc.filename }), loading: 'lazy' })) : null)));
  if (term) await find();
  (document.getElementById(`chunk-${chunkId}`) || main.querySelector('.chunk mark'))?.scrollIntoView({ block: 'center' });
}
