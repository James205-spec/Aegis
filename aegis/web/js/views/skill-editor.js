// Skill-Editor (2026-12-10).
// Eigene Seite #/skills/neu bzw. #/skills/s/<id>: links die Abschnitte, rechts der Inhalt. Anleitung als Markdown mit
// Werkzeugleiste und Live-Vorschau, Eingaben, Ablauf, Werkzeuge, Konnektoren & Geld, Ressourcen, Rechte, Fassungen.
// Strg/⌘+S speichert. Im Systemprompt steht nur die Kurzbeschreibung – alles andere lädt Ægis erst, wenn es den
// Skill benutzt (load_skill), deshalb dürfen Anleitung und Ressourcen sehr lang sein.
// i18n: all texts from the catalog
import { api, del, get, post, put } from '../api.js';
import { navigate } from '../app.js';
import { brandIcon } from '../brand-icons.js';
import { actionSheet, clear, confirmDialog, dateTime, field, h, icon, markdown, modal, relTime, toast } from '../ui.js';
import { NETWORK_ICON } from './skills-tresor.js';
import { lazy, locale, localTools, t } from '../i18n.js';

export const SKILL_ICONS = ['spark', 'notes', 'mail', 'doc', 'search', 'letter', 'calendar', 'globe', 'scale', 'users', 'calc', 'shield',
  'chart', 'table', 'slides', 'layers', 'clock', 'sunrise', 'bolt', 'rocket', 'target', 'bulb', 'heart', 'star', 'gem', 'code', 'terminal',
  'server', 'building', 'phone', 'chat', 'book', 'tasks', 'flame', 'compass', 'leaf', 'coffee', 'palette', 'trophy', 'crown', 'atom', 'planet'];
export const SKILL_COLORS = ['#6db3ff', '#8f69ff', '#22c55e', '#f59e0b', '#ef4444', '#ec4899', '#14b8a6', '#0ea5e9', '#a3e635', '#f97316', '#64748b'];
const TYPES = lazy(() => ({ text: t('skilled.text'), text_lang: t('skilled.langerText'), zahl: t('skilled.zahl'), datum: t('skilled.datum'), auswahl: t('skilled.auswahl'), ja_nein: t('skilled.jaNein'), email: t('skilled.eMailAdresse'), link: t('skilled.link'), betrag: t('skilled.geldbetrag') }));
const TEMPLATES = lazy(() => ({
  [t('skilled.tpl.steps')]: t('skilled.tpl.stepsBody'),
  [t('skilled.tpl.answer')]: t('skilled.tonFreundlichKlarPer'),
  [t('skilled.tpl.checklist')]: t('skilled.tpl.checklistBody'),
  [t('skilled.tpl.connector')]: t('skilled.ablauf1LiesMit'),
}));
const SECTIONS = lazy(() => [['basis', t('skilled.grundlagen'), 'spark'], ['anleitung', t('skilled.anleitung'), 'notes'], ['eingaben', t('skilled.eingaben'), 'list'], ['ablauf', t('skilled.ablauf'), 'tasks'],
  ['werkzeuge', t('skilled.werkzeuge'), 'tool'], ['verbindungen', t('skilled.konnektorenGeld'), 'network'], ['ressourcen', t('skilled.ressourcen'), 'folder'], ['rechte', t('skilled.rechte'), 'shield'], ['vorschau', t('skilled.soSiehtGisIhn'), 'eye']]);

function sw(label, checked, hint) {
  const input = h('input', { type: 'checkbox', checked });
  return { input, row: h('label', { class: 'sk-toggle' }, h('span', { class: 'sk-toggle-text' }, h('strong', {}, label), hint ? h('small', {}, hint) : null), h('span', { class: 'switch' }, input, h('i'))) };
}

export async function renderSkillEditor(main, skillId) {
  const [skill, tools, tresor, versions] = await Promise.all([
    skillId ? get(`/skills/${skillId}`) : Promise.resolve(null), get('/tools').then(localTools), get('/tresor'),
    skillId ? get(`/skills/${skillId}/versionen`) : Promise.resolve([])]);
  if (skill && skill.kind) { navigate('#/skills'); return; }
  const ex = skill?.extra || {};
  const st = {
    name: skill?.name || '', description: skill?.description || '', instructions: skill?.instructions || '', icon: skill?.icon || 'spark',
    enabled: skill ? !!skill.enabled : true, color: ex.color || SKILL_COLORS[0], category: ex.category || '', triggers: [...(ex.triggers || [])],
    output: ex.output || '', inputs: structuredClone(ex.inputs || []), steps: structuredClone(ex.steps || []), tools: [...(ex.tools || [])],
    connectors: [...(ex.connectors || [])], wallets: [...(ex.wallets || [])], resources: structuredClone(ex.resources || []),
    access: { everyone: true, telegram: true, confirm: false, ...(ex.access || {}) },
  };
  let dirty = false;
  const page = h('div', { class: 'page sk-page sk-editor-page' });
  const title = h('h1', {}, st.name || t('skilled.neuerSkill'));
  const dirtyDot = h('span', { class: 'sk-dirty', hidden: true }, t('skilled.nichtGespeichert'));
  const touch = () => { dirty = true; dirtyDot.hidden = false; title.textContent = st.name || t('skilled.neuerSkill'); badge.style.setProperty('--sk', st.color); clear(badge, icon(st.icon, 26)); renderPreview(); };
  const badge = h('div', { class: 'sk-editor-badge', style: { '--sk': st.color } }, icon(st.icon, 26));

  // --- Grundlagen ----------------------------------------------------------------------------------------------
  const name = h('input', { type: 'text', name: 'name', value: st.name, placeholder: t('skilled.zBReklamationBearbeiten'), maxlength: 80, onInput: (e) => { st.name = e.target.value; touch(); } });
  const descCount = h('span', { class: 'sk-count' });
  const description = h('textarea', { name: 'description', rows: 2, maxlength: 1000, placeholder: t('skilled.wannSollGisDiesen'),
    onInput: (e) => { st.description = e.target.value; descCount.textContent = t('skilled.zeichen', { descriptionCount: st.description.length }); touch(); } }, st.description);
  descCount.textContent = t('skilled.zeichen', { descriptionCount: st.description.length });
  const category = h('input', { type: 'text', value: st.category, list: 'sk-cats', placeholder: t('skilled.zBVertrieb'), onInput: (e) => { st.category = e.target.value; touch(); } });
  const iconGrid = h('div', { class: 'sk-icon-grid' }, SKILL_ICONS.map((n) => h('button', { type: 'button', class: n === st.icon ? 'active' : '', title: n,
    onClick: (e) => { st.icon = n; iconGrid.querySelectorAll('button').forEach((b) => b.classList.toggle('active', b === e.currentTarget)); touch(); } }, icon(n, 18))));
  const colorRow = h('div', { class: 'sk-colors' }, SKILL_COLORS.map((c) => h('button', { type: 'button', class: c === st.color ? 'active' : '', style: { '--c': c }, title: c,
    onClick: (e) => { st.color = c; colorRow.querySelectorAll('button').forEach((b) => b.classList.toggle('active', b === e.currentTarget)); touch(); } })));
  const trigList = h('div', { class: 'sk-chips-edit' });
  const trigInput = h('input', { type: 'text', placeholder: t('skilled.beispielsatzEintippenUndEnter') });
  const drawTriggers = () => clear(trigList, st.triggers.map((trigger, i) => h('span', { class: 'sk-chip' }, `„${trigger}“`, h('button', { type: 'button', 'aria-label': t('skilled.entfernen'), onClick: () => { st.triggers.splice(i, 1); drawTriggers(); touch(); } }, icon('x', 12)))), trigInput);
  trigInput.addEventListener('keydown', (e) => { if (e.key === 'Enter' && trigInput.value.trim()) { e.preventDefault(); st.triggers.push(trigInput.value.trim()); trigInput.value = ''; drawTriggers(); touch(); trigList.querySelector('input').focus(); } });
  drawTriggers();
  const basis = h('div', { class: 'form' },
    h('div', { class: 'sk-basis-top' }, badge, h('div', { class: 'sk-grow' }, field(t('skilled.name'), name))),
    h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('skilled.kurzbeschreibung'), descCount), description,
      h('span', { class: 'field-help' }, t('skilled.stehtImSystempromptDaran'))),
    h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('skilled.beispielsaetze')), trigList, h('span', { class: 'field-help' }, t('skilled.soKoennteJemandFragen'))),
    h('div', { class: 'sk-form-row' }, field(t('skilled.kategorie'), category), h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('skilled.farbe')), colorRow)),
    h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('skilled.symbol')), iconGrid),
    h('datalist', { id: 'sk-cats' }, [t('skilled.buero'), t('skilled.vertrieb'), t('skilled.einkauf'), t('skilled.kommunikation'), t('skilled.recherche'), t('skilled.finanzen'), t('skilled.zuhause'), t('skilled.technik'), t('skilled.privat')].map((c) => h('option', { value: c }))));

  // --- Anleitung -----------------------------------------------------------------------------------------------
  const editor = h('textarea', { class: 'sk-code', name: 'instructions', spellcheck: 'true', placeholder: t('skilled.schreibHierDieAnleitung'),
    onInput: (e) => { st.instructions = e.target.value; stats(); touch(); livePreview(); } }, st.instructions);
  const preview = h('div', { class: 'sk-md-preview md' });
  const statLine = h('span', { class: 'sk-count' });
  const stats = () => { const c = st.instructions.length; statLine.textContent = t('skilled.zeichenTokensZeilenBis', { c: c.toLocaleString(locale()), ceil: Math.ceil(c / 4).toLocaleString(locale()), splitCount: st.instructions.split('\n').length }); };
  let previewTimer = 0;
  const livePreview = () => { clearTimeout(previewTimer); previewTimer = setTimeout(() => { preview.innerHTML = markdown(st.instructions || t('skilled.nochLeer')); }, 120); };
  stats(); livePreview();
  const wrap = (before, after = '', placeholder = '') => {
    const { selectionStart: a, selectionEnd: b, value } = editor;
    const inner = value.slice(a, b) || placeholder;
    editor.setRangeText(before + inner + after, a, b, 'end');
    if (!value.slice(a, b) && placeholder) { editor.selectionStart = a + before.length; editor.selectionEnd = a + before.length + inner.length; }
    editor.focus(); editor.dispatchEvent(new Event('input'));
  };
  const linePrefix = (prefix) => {
    const { selectionStart: a, value } = editor;
    const start = value.lastIndexOf('\n', a - 1) + 1;
    editor.setRangeText(prefix, start, start, 'end'); editor.focus(); editor.dispatchEvent(new Event('input'));
  };
  const insertTool = () => actionSheet({ title: t('skilled.werkzeugEinfuegen'), actions: tools.filter((tool) => tool.enabled).slice(0, 400).map((tool) => ({ label: `${tool.label} · ${tool.name}`, run: () => wrap(tool.name) })) });
  const insertInput = () => {
    if (!st.inputs.length) { toast(t('skilled.legZuerstUnterEingaben')); return; }
    actionSheet({ title: t('skilled.eingabeEinfuegen'), actions: st.inputs.map((i) => ({ label: `{${i.name}} – ${i.label}`, run: () => wrap(`{${i.name}}`) })) });
  };
  const insertTemplate = () => actionSheet({ title: t('skilled.vorlageEinfuegen'), actions: Object.entries(TEMPLATES).map(([k, v]) => ({ label: k, icon: 'notes', run: () => wrap(`${editor.value && !editor.value.endsWith('\n') ? '\n\n' : ''}${v}`) })) });
  const tb = (label, ico, fn, titleText) => h('button', { type: 'button', class: 'sk-tb', title: titleText || label, onClick: fn }, ico ? icon(ico, 15) : null, ico ? null : label);
  const modeBtns = h('div', { class: 'sk-seg' });
  let mode = window.innerWidth > 1100 ? 'split' : 'edit';
  const editArea = h('div', { class: 'sk-md-area' }, editor, preview);
  const setMode = (m) => { mode = m; editArea.dataset.mode = m; modeBtns.querySelectorAll('button').forEach((b) => b.classList.toggle('active', b.dataset.m === m)); };
  [['edit', t('skilled.schreiben')], ['split', t('skilled.beides')], ['preview', t('skilled.vorschau')]].forEach(([m, l]) => modeBtns.append(h('button', { type: 'button', 'data-m': m, onClick: () => setMode(m) }, l)));
  setMode(mode);
  const output = h('textarea', { rows: 3, placeholder: t('skilled.zBTabelleMit'), onInput: (e) => { st.output = e.target.value; touch(); } }, st.output);
  editor.addEventListener('keydown', (e) => {
    if (e.key === 'Tab') { e.preventDefault(); wrap('  '); }
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'b') { e.preventDefault(); wrap('**', '**', t('skilled.boldSample')); }
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'i') { e.preventDefault(); wrap('*', '*', t('skilled.italicSample')); }
  });
  const anleitung = h('div', { class: 'sk-md' },
    h('div', { class: 'sk-toolbar' },
      tb('H', 'v-balken', () => linePrefix('## '), t('skilled.ueberschrift')), tb('B', null, () => wrap('**', '**', t('skilled.boldSample')), t('skilled.fettStrgB')), tb('I', null, () => wrap('*', '*', t('skilled.italicSample')), t('skilled.kursivStrgI')),
      tb('', 'list', () => linePrefix('- '), t('skilled.liste')), tb('1.', null, () => linePrefix('1. '), t('skilled.nummerierteListe')), tb('', 'check', () => linePrefix('- [ ] '), t('skilled.pruefpunkt')),
      tb('', 'code', () => wrap('\n```\n', '\n```\n', t('skilled.code')), t('skilled.code')), tb('', 'table', () => wrap(t('skilled.spalteSpalte')), t('skilled.tabelle')),
      h('span', { class: 'sk-tb-sep' }),
      h('button', { type: 'button', class: 'sk-tb wide', onClick: insertTool }, icon('tool', 14), t('skilled.werkzeug')),
      h('button', { type: 'button', class: 'sk-tb wide', onClick: insertInput }, icon('list', 14), t('skilled.eingabe')),
      h('button', { type: 'button', class: 'sk-tb wide', onClick: insertTemplate }, icon('layers', 14), t('skilled.vorlage')),
      h('span', { class: 'sk-grow' }), modeBtns),
    editArea, h('div', { class: 'sk-md-foot' }, statLine),
    field(t('skilled.soSollDasErgebnis'), output, t('skilled.optionalFormatLaengeTon')));

  // --- Eingaben ------------------------------------------------------------------------------------------------
  const inputsBox = h('div', { class: 'sk-rows' });
  const drawInputs = () => clear(inputsBox, st.inputs.length ? st.inputs.map((inp, i) => {
    const opts = h('input', { type: 'text', value: (inp.options || []).join(', '), placeholder: t('skilled.option1Option2'), onInput: (e) => { inp.options = e.target.value.split(',').map((x) => x.trim()).filter(Boolean); touch(); } });
    return h('div', { class: 'sk-row-card glass' },
      h('div', { class: 'sk-row-grid' },
        field(t('skilled.inputName', { ph: `{${t('skilled.phWord')}}` }), h('input', { type: 'text', value: inp.name, placeholder: t('skilled.inputNamePlaceholder'), class: 'sk-mono', onInput: (e) => { inp.name = e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, '_'); e.target.value = inp.name; touch(); } })),
        field(t('skilled.bezeichnung'), h('input', { type: 'text', value: inp.label, placeholder: t('skilled.kunde'), onInput: (e) => { inp.label = e.target.value; touch(); } })),
        field(t('skilled.typ'), h('select', { onChange: (e) => { inp.type = e.target.value; drawInputs(); touch(); } }, Object.entries(TYPES).map(([k, l]) => h('option', { value: k, selected: inp.type === k }, l)))),
        field(t('skilled.vorgabe'), h('input', { type: 'text', value: inp.default || '', placeholder: t('skilled.defaultPlaceholder'), onInput: (e) => { inp.default = e.target.value; touch(); } }))),
      inp.type === 'auswahl' ? field(t('skilled.auswahl'), opts) : null,
      h('div', { class: 'sk-row-foot' }, sw(t('skilled.pflicht'), !!inp.required).row, h('span', { class: 'sk-grow' }),
        h('button', { type: 'button', class: 'icon-btn', title: t('skilled.nachOben'), disabled: i === 0, onClick: () => { st.inputs.splice(i - 1, 0, st.inputs.splice(i, 1)[0]); drawInputs(); touch(); } }, icon('up', 16)),
        h('button', { type: 'button', class: 'icon-btn', title: t('skilled.entfernen'), onClick: () => { st.inputs.splice(i, 1); drawInputs(); touch(); } }, icon('trash', 16))));
  }) : h('p', { class: 'muted sk-empty-line' }, t('skilled.keineEingabenGisNimmt')));
  inputsBox.addEventListener('change', (e) => {
    if (e.target.type !== 'checkbox') return;
    const cards = [...inputsBox.querySelectorAll('.sk-row-card')];
    const idx = cards.indexOf(e.target.closest('.sk-row-card'));
    if (idx >= 0) { st.inputs[idx].required = e.target.checked; touch(); }
  });
  drawInputs();
  const eingaben = h('div', {}, h('p', { class: 'muted' }, t('skilled.wasGisFuerDen')),
    inputsBox, h('button', { type: 'button', class: 'btn ghost sk-add', onClick: () => { st.inputs.push({ name: '', label: '', type: 'text', required: false, default: '' }); drawInputs(); touch(); } }, icon('plus', 16), t('skilled.eingabeHinzufuegen')));

  // --- Ablauf --------------------------------------------------------------------------------------------------
  const stepsBox = h('ol', { class: 'sk-steps' });
  const drawSteps = () => clear(stepsBox, st.steps.map((s, i) => h('li', { class: 'sk-step glass' },
    h('span', { class: 'sk-step-no' }, String(i + 1)),
    h('div', { class: 'sk-grow' },
      h('input', { type: 'text', value: s.title, placeholder: t('skilled.schrittZBAngebot'), class: 'sk-step-title', onInput: (e) => { s.title = e.target.value; touch(); } }),
      h('textarea', { rows: 2, placeholder: t('skilled.detailsOptionalWomitWorauf'), onInput: (e) => { s.text = e.target.value; touch(); } }, s.text || '')),
    h('div', { class: 'sk-step-tools' },
      h('button', { type: 'button', class: 'icon-btn', title: t('skilled.nachOben'), disabled: i === 0, onClick: () => { st.steps.splice(i - 1, 0, st.steps.splice(i, 1)[0]); drawSteps(); touch(); } }, icon('up', 15)),
      h('button', { type: 'button', class: 'icon-btn', title: t('skilled.nachUnten'), disabled: i === st.steps.length - 1, onClick: () => { st.steps.splice(i + 1, 0, st.steps.splice(i, 1)[0]); drawSteps(); touch(); } }, icon('down', 15)),
      h('button', { type: 'button', class: 'icon-btn', title: t('skilled.entfernen'), onClick: () => { st.steps.splice(i, 1); drawSteps(); touch(); } }, icon('trash', 15))))));
  drawSteps();
  const ablauf = h('div', {}, h('p', { class: 'muted' }, t('skilled.optionalDerAblaufAls')), stepsBox,
    h('button', { type: 'button', class: 'btn ghost sk-add', onClick: () => { st.steps.push({ title: '', text: '' }); drawSteps(); touch(); stepsBox.lastElementChild?.querySelector('input')?.focus(); } }, icon('plus', 16), t('skilled.schrittHinzufuegen')));

  // --- Werkzeuge -----------------------------------------------------------------------------------------------
  const toolSearch = h('input', { type: 'search', placeholder: t('skilled.werkzeugSuchen'), class: 'sk-search-small' });
  const toolsBox = h('div', { class: 'sk-tool-groups' });
  const drawTools = () => {
    const q = toolSearch.value.trim().toLowerCase();
    const cats = [...new Set(tools.map((tool) => tool.category))];
    clear(toolsBox, cats.map((c) => {
      const list = tools.filter((tool) => tool.category === c && (!q || `${tool.label} ${tool.name} ${tool.description}`.toLowerCase().includes(q)));
      if (!list.length) return null;
      return h('div', { class: 'sk-tool-group' }, h('h4', {}, c), h('div', { class: 'sk-tool-chips' }, list.map((tool) => h('button', {
        type: 'button', class: `sk-tool-chip ${st.tools.includes(tool.name) ? 'on' : ''} ${tool.enabled ? '' : 'off'}`, title: tool.description,
        onClick: (e) => { const at = st.tools.indexOf(tool.name); if (at >= 0) st.tools.splice(at, 1); else st.tools.push(tool.name); e.currentTarget.classList.toggle('on'); touch(); counter(); },
      }, st.tools.includes(tool.name) ? icon('check', 13) : null, tool.label))));
    }));
  };
  const toolCount = h('span', { class: 'sk-count' });
  const counter = () => { toolCount.textContent = st.tools.length ? t('skilled.gewaehlt', { toolsCount: st.tools.length }) : t('skilled.keineAuswahlAlleErlaubten'); };
  toolSearch.addEventListener('input', drawTools);
  drawTools(); counter();
  const werkzeuge = h('div', {}, h('p', { class: 'muted' }, t('skilled.welcheWerkzeugeDerSkill')),
    h('div', { class: 'sk-row-head' }, toolSearch, toolCount), toolsBox);

  // --- Konnektoren & Geld --------------------------------------------------------------------------------------
  const pick = (list, id, el) => { const at = list.indexOf(id); if (at >= 0) list.splice(at, 1); else list.push(id); el.classList.toggle('on'); touch(); };
  const verbindungen = h('div', {},
    h('h3', { class: 'sk-sub' }, t('skilled.konnektoren')),
    tresor.connectors.length ? h('div', { class: 'sk-pick-grid' }, tresor.connectors.map((c) => h('button', { type: 'button', class: `sk-pick ${st.connectors.includes(c.id) ? 'on' : ''}`,
      onClick: (e) => pick(st.connectors, c.id, e.currentTarget) }, brandIcon(c.icon, 34), h('span', {}, h('strong', {}, c.name), h('small', {}, c.type_name)), h('i', { class: 'sk-pick-check' }, icon('check', 14)))))
      : h('p', { class: 'muted' }, t('skilled.nochKeineKonnektorenVerbunden'), h('a', { href: '#/skills?bereich=konnektoren' }, t('skilled.jetztVerbinden'))),
    h('h3', { class: 'sk-sub' }, t('skilled.walletsKonten')),
    (tresor.wallets || []).length ? h('div', { class: 'sk-pick-grid' }, tresor.wallets.map((w) => h('button', { type: 'button', class: `sk-pick ${st.wallets.includes(w.id) ? 'on' : ''}`,
      onClick: (e) => pick(st.wallets, w.id, e.currentTarget) }, brandIcon(NETWORK_ICON[w.network] || 'wallet', 34), h('span', {}, h('strong', {}, w.name), h('small', {}, t('skilled.bisTag', { pro_tag: w.usage.grenzen.pro_tag, v2: w.locked ? t('skilled.gesperrt') : '' }))), h('i', { class: 'sk-pick-check' }, icon('check', 14)))))
      : h('p', { class: 'muted' }, t('skilled.keineWalletAngelegt'), h('a', { href: '#/skills/geld' }, t('skilled.geldEinrichten'))),
    h('p', { class: 'note' }, icon('shield', 14), t('skilled.zugangsdatenBleibenImTresor')));

  // --- Ressourcen ----------------------------------------------------------------------------------------------
  const resBox = h('div', { class: 'sk-res-grid' });
  const editResource = (res, isNew) => {
    const rname = h('input', { type: 'text', value: res.name, placeholder: t('skilled.zBPreisliste2026') });
    const rtext = h('textarea', { class: 'sk-code sk-res-text', rows: 18, placeholder: t('skilled.inhaltTextMarkdownCSV') }, res.content);
    const count = h('span', { class: 'sk-count' }, t('skilled.zeichen2', { contentCount: res.content.length.toLocaleString(locale()) }));
    rtext.addEventListener('input', () => { count.textContent = t('skilled.zeichen3', { valueCount: rtext.value.length.toLocaleString(locale()) }); });
    modal({ title: isNew ? t('skilled.neueRessource') : res.name, wide: true, body: h('div', { class: 'form' }, field(t('skilled.name'), rname), rtext, count),
      actions: [!isNew ? { label: t('skilled.entfernen'), kind: 'danger', run: () => { st.resources.splice(st.resources.indexOf(res), 1); drawRes(); touch(); } } : null, { label: t('common.cancel') },
        { label: t('skilled.uebernehmen'), kind: 'primary', run: () => {
          if (!rname.value.trim()) { toast(t('skilled.bitteEinenNamenEingeben'), 'error'); return false; }
          res.name = rname.value.trim(); res.content = rtext.value;
          if (isNew) st.resources.push(res);
          drawRes(); touch(); return true;
        } }].filter(Boolean) });
  };
  const fileIn = h('input', { type: 'file', multiple: true, accept: '.md,.txt,.csv,.json,.html,.xml,.yaml,.yml,.py,.js,.sql,.sh', hidden: true,
    onChange: async (e) => {
      for (const f of e.target.files) {
        if (f.size > 1_500_000) { toast(t('skilled.zuGrossHoechstens1', { name: f.name }), 'error'); continue; }
        st.resources.push({ name: f.name.replace(/\.[^.]+$/, ''), content: await f.text() });
      }
      e.target.value = ''; drawRes(); touch();
    } });
  const drawRes = () => clear(resBox, st.resources.map((r) => h('button', { type: 'button', class: 'sk-res glass', onClick: () => editResource(r, false) },
    icon('doc', 22), h('strong', {}, r.name), h('small', { class: 'muted' }, t('skilled.zeichen2', { contentCount: r.content.length.toLocaleString(locale()) })), h('p', { class: 'muted' }, r.content.slice(0, 90)))),
  h('button', { type: 'button', class: 'sk-res sk-res-add', onClick: () => editResource({ name: '', content: '' }, true) }, icon('plus', 22), h('strong', {}, t('skilled.textAnlegen'))),
  h('button', { type: 'button', class: 'sk-res sk-res-add', onClick: () => fileIn.click() }, icon('upload', 22), h('strong', {}, t('skilled.dateienHinzufuegen')), h('small', { class: 'muted' }, t('skilled.mdTxtCsvCode'))));
  drawRes();
  const ressourcen = h('div', {}, h('p', { class: 'muted' }, t('skilled.zusatzwissenNurFuerDiesen')), resBox, fileIn);

  // --- Rechte --------------------------------------------------------------------------------------------------
  const active = sw(t('skilled.aktiv'), st.enabled, t('skilled.ausgeschaltetKenntGisDen'));
  const everyone = sw(t('skilled.auchMitarbeiterDuerfenIhn'), st.access.everyone, t('skilled.ausNurAdmins'));
  const telegram = sw(t('skilled.ueberTelegramNutzbar'), st.access.telegram);
  const confirmIt = sw(t('skilled.vorAenderungenNachfragen'), st.access.confirm, t('skilled.gisFragtEinmalSoll'));
  [active, everyone, telegram, confirmIt].forEach((box) => box.input.addEventListener('change', () => {
    st.enabled = active.input.checked; st.access = { everyone: everyone.input.checked, telegram: telegram.input.checked, confirm: confirmIt.input.checked }; touch();
  }));
  const rechte = h('div', { class: 'sk-toggles' }, active.row, everyone.row, telegram.row, confirmIt.row);

  // --- Vorschau ------------------------------------------------------------------------------------------------
  const previewBox = h('div', { class: 'sk-preview' });
  const renderPreview = () => {
    const slug = skill?.slug || (st.name || 'neuer-skill').toLowerCase().replace(/\u00e4/g, 'ae').replace(/\u00f6/g, 'oe').replace(/\u00fc/g, 'ue').replace(/\u00df/g, 'ss').replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');
    clear(previewBox,
      h('div', { class: 'sk-preview-block' }, h('span', { class: 'sk-preview-label' }, t('skilled.imSystempromptImmer')), h('code', { class: 'sk-mono' }, `- ${slug}: ${st.description || '…'}`)),
      h('div', { class: 'sk-preview-block' }, h('span', { class: 'sk-preview-label' }, t('skilled.beimLadenLoadSkill')),
        h('ul', { class: 'sk-preview-list' },
          h('li', {}, icon('notes', 14), t('skilled.anleitungZeichen', { instructionsCount: st.instructions.length.toLocaleString(locale()) })),
          st.inputs.length ? h('li', {}, icon('list', 14), t('skilled.eingaben2', { map: st.inputs.map((i) => `${i.label || i.name}${i.required ? '*' : ''}`).join(', ') })) : null,
          st.steps.length ? h('li', {}, icon('tasks', 14), t('skilled.ablaufInSchritten', { stepsCount: st.steps.length })) : null,
          st.tools.length ? h('li', {}, icon('tool', 14), t('skilled.werkzeuge2', { tools: st.tools.join(', ') })) : null,
          st.connectors.length ? h('li', {}, icon('network', 14), t('skilled.konnektoren2', { map: tresor.connectors.filter((c) => st.connectors.includes(c.id)).map((c) => c.name).join(', ') })) : null,
          st.wallets.length ? h('li', {}, icon('gem', 14), t('skilled.wallets', { map: (tresor.wallets || []).filter((w) => st.wallets.includes(w.id)).map((w) => w.name).join(', ') })) : null,
          st.resources.length ? h('li', {}, icon('folder', 14), t('skilled.ressourcenBeiBedarf', { map: st.resources.map((r) => r.name).join(', ') })) : null,
          h('li', {}, icon('shield', 14), t('skilled.telegram', { v1: st.access.everyone ? t('skilled.alle') : t('skilled.nurAdmins'), v2: st.access.telegram ? t('skilled.yes') : t('skilled.no'), v3: st.access.confirm ? t('skilled.fragtVorher') : '' })))),
      h('div', { class: 'sk-preview-block' }, h('span', { class: 'sk-preview-label' }, t('skilled.imChatAufrufen')), h('code', { class: 'sk-mono' }, `/${slug}`)));
  };
  renderPreview();
  const versionsBox = versions.length ? h('div', { class: 'sk-versions' }, h('h3', { class: 'sk-sub' }, icon('clock', 16), t('skilled.fruehereFassungen')),
    h('ul', {}, versions.slice(0, 12).map((v) => h('li', {}, h('span', {}, h('strong', {}, dateTime(v.ts)), h('small', { class: 'muted' }, t('skilled.zeichen4', { v1: v.user || '—', chars: v.chars.toLocaleString(locale()), v3: v.resources ? t('skilled.ressourcen2', { resources: v.resources }) : '' }))),
      h('button', { type: 'button', class: 'btn small ghost', onClick: async () => {
        if (!await confirmDialog(t('skilled.fassungZurueckholen'), t('skilled.dieFassungVomWird', { ts: dateTime(v.ts) }), t('skilled.zurueckholen'))) return;
        await post(`/skills/${skill.id}/versionen/${v.id}`); dirty = false; toast(t('skilled.fassungZurueckgeholt')); renderSkillEditor(main, skill.id);
      } }, icon('retry', 14), t('skilled.zurueckholen')))))) : null;

  // --- Speichern & Menü ----------------------------------------------------------------------------------------
  const save = async () => {
    if (!st.name.trim() || !st.description.trim() || !st.instructions.trim()) { toast(t('skilled.nameKurzbeschreibungUndAnleitung'), 'error'); return null; }
    const body = { name: st.name, description: st.description, instructions: st.instructions, icon: st.icon, enabled: st.enabled,
      extra: { color: st.color, category: st.category, triggers: st.triggers, output: st.output, inputs: st.inputs.filter((i) => i.name), steps: st.steps,
        tools: st.tools, connectors: st.connectors, wallets: st.wallets, resources: st.resources, access: st.access } };
    const saved = skill ? await put(`/skills/${skill.id}`, body) : await post('/skills', body);
    dirty = false; dirtyDot.hidden = true;
    toast(t('skilled.gespeichertImChat', { slug: saved.slug }));
    if (!skill) navigate(`#/skills/s/${saved.id}`);
    return saved;
  };
  const saveBtn = h('button', { class: 'btn primary', type: 'button', onClick: async (e) => { e.currentTarget.disabled = true; try { await save(); } catch (error) { toast(error.message, 'error'); } e.currentTarget.disabled = false; } }, icon('check', 16), t('common.save'));
  const more = () => actionSheet({ title: st.name || t('skilled.skill'), actions: [
    { label: t('skilled.imChatAusprobieren'), icon: 'chat', run: async () => { if (dirty) await save(); navigate(`#/chat?text=${encodeURIComponent(`/${skill?.slug || ''} `)}`); } },
    skill ? { label: t('skilled.exportierenZIPMitSKILL'), icon: 'download', run: () => { window.location.href = `/api/skills/${skill.id}/export`; } } : null,
    skill ? { label: t('skilled.kopieAnlegen'), icon: 'copy', run: async () => { const c = await post(`/skills/${skill.id}/kopie`); navigate(`#/skills/s/${c.id}`); } } : null,
    skill && !skill.builtin ? { label: t('common.delete'), icon: 'trash', danger: true, run: async () => { if (!await confirmDialog(t('skilled.skillLoeschen'), t('skilled.wirdGeloescht', { name: skill.name }))) return; await del(`/skills/${skill.id}`); dirty = false; navigate('#/skills'); } } : null,
  ].filter(Boolean) });
  const onKey = (e) => { if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 's' && page.isConnected) { e.preventDefault(); save().catch((error) => toast(error.message, 'error')); } };
  document.addEventListener('keydown', onKey);
  const beforeUnload = (e) => { if (dirty && page.isConnected) { e.preventDefault(); e.returnValue = ''; } };
  window.addEventListener('beforeunload', beforeUnload);

  const panes = { basis, anleitung, eingaben, ablauf, werkzeuge, verbindungen, ressourcen, rechte, vorschau: h('div', {}, previewBox, versionsBox) };
  const countOf = { eingaben: () => st.inputs.length, ablauf: () => st.steps.length, werkzeuge: () => st.tools.length, verbindungen: () => st.connectors.length + st.wallets.length, ressourcen: () => st.resources.length };
  const nav = h('nav', { class: 'sk-editor-nav' }, SECTIONS.map(([id, label, ico]) => h('a', { href: `#sk-${id}`, class: 'sk-nav-link', onClick: (e) => {
    e.preventDefault(); page.querySelector(`#sk-${id}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  } }, icon(ico, 16), h('span', {}, label), countOf[id] ? h('em', { class: 'sk-nav-count', 'data-c': id }) : null)));
  const refreshCounts = () => nav.querySelectorAll('[data-c]').forEach((el) => { const n = countOf[el.dataset.c](); el.textContent = n ? String(n) : ''; });
  refreshCounts();
  page.addEventListener('input', refreshCounts); page.addEventListener('click', () => setTimeout(refreshCounts, 0));
  const sections = SECTIONS.map(([id, label, ico]) => h('section', { class: `panel glass sk-sec sk-sec-${id}`, id: `sk-${id}` }, h('h2', {}, icon(ico, 18), label), panes[id]));

  clear(page,
    h('a', { class: 'back', href: '#/skills' }, icon('chevron', 14), t('skilled.skills')),
    h('div', { class: 'page-head sk-editor-head' },
      h('div', {}, title, h('p', { class: 'muted' }, skill ? `/${skill.slug}${skill.updated_at ? t('skilled.zuletztGeaendert', { updated_at: relTime(skill.updated_at) }) : ''}${skill.builtin ? t('skilled.mitgeliefert') : ''}` : t('skilled.eigenerSkillOhneGrenzen'), dirtyDot)),
      h('div', { class: 'sk-head-actions' }, h('button', { class: 'btn ghost', type: 'button', onClick: more, 'aria-label': t('skilled.mehr') }, icon('more', 18)), saveBtn)),
    h('div', { class: 'sk-editor' }, nav, h('div', { class: 'sk-editor-main' }, sections)));
  clear(main, page);
  if (!skill) name.focus();
  return () => { document.removeEventListener('keydown', onKey); window.removeEventListener('beforeunload', beforeUnload); };
}

export async function importSkill(done) {
  const input = h('input', { type: 'file', accept: '.zip,.md', hidden: true });
  document.body.append(input);
  input.addEventListener('change', async () => {
    const file = input.files[0];
    input.remove();
    if (!file) return;
    const form = new FormData();
    form.append('file', file);
    try {
      const made = await api('/skills/import', { method: 'POST', form });
      toast(t('skilled.importiertNochAusgeschaltetPruefen', { name: made.name }));
      done?.(made);
    } catch (error) { toast(error.message, 'error'); }
  });
  input.click();
}
