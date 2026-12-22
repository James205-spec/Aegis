// Einstellungen → Systemprompt: Administratoren sehen alles, was Ægis einem Modell als Anweisung mitgibt, und ändern es.
//   Grundanweisung – die Vorlage in drei Varianten (Cloud-Modelle, lokale Modelle, kurze Nachrichten)
//   Bausteine      – Abschnitte für besondere Gespräche (Sprache, Akte, WhatsApp, KI-Team …), feste Texte änderbar,
//                    berechnete Abschnitte mit einem echten Beispiel
//   Werkzeuge      – Name, Beschreibung und Parameter jedes Werkzeugs, Beschreibungen änderbar
// Die Vorschau zeigt den vollständigen Prompt und die Werkzeugliste, so wie das Modell sie gerade bekäme.
// i18n: all texts from the catalog
import { get, post, put } from './api.js';
import { clear, confirmDialog, h, icon, modal, relTime, toast } from './ui.js';
import { locale, t } from './i18n.js';

const tokens = (text) => Math.max(1, Math.round((text || '').length / 3.6));  // grob wie estimate_tokens
const de = (n) => Number(n || 0).toLocaleString(locale());

/** Textfeld mit Zähler, Speichern und Zurücksetzen – gemeinsam für Grundanweisung, Bausteine und Werkzeuge. */
function editor({ value, original, customized, rows = 8, max, label, mono = true, onSave, onReset, extra = [] }) {
  const area = h('textarea', { class: `sp-text ${mono ? '' : 'sp-prose'}`, rows, spellcheck: false, maxlength: max, 'aria-label': label }, value);
  const count = h('span', { class: 'muted small sp-count' });
  const saveBtn = h('button', { class: 'btn primary', type: 'button' }, icon('check', 15), t('common.save'));
  const resetBtn = h('button', { class: 'btn', type: 'button' }, icon('retry', 15), t('sysprompt.aufStandardZuruecksetzen'));
  const update = () => {
    const changed = area.value !== original;
    saveBtn.disabled = !changed;
    resetBtn.disabled = !customized && !changed;
    clear(count, t('sysprompt.zeichenEtwaToken', { de: de(area.value.length), de2: de(tokens(area.value)) }), changed ? t('sysprompt.ungespeichert') : '');
  };
  area.addEventListener('input', update);
  saveBtn.addEventListener('click', async () => {
    saveBtn.disabled = true;
    try { await onSave(area.value); } catch (error) { toast(error.message, 'error'); update(); }
  });
  resetBtn.addEventListener('click', async () => {
    if (!customized) { area.value = original; area.dispatchEvent(new Event('input')); return; }
    try { await onReset(); } catch (error) { toast(error.message, 'error'); }
  });
  const insert = (key) => {
    const start = area.selectionStart ?? area.value.length;
    area.setRangeText(key, start, area.selectionEnd ?? start, 'end');
    area.focus();
    area.dispatchEvent(new Event('input'));
  };
  update();
  return { area, insert, node: h('div', { class: 'sp-editor' }, area, h('div', { class: 'sp-actions' }, count, h('span', { class: 'grow' }), ...extra, resetBtn, saveBtn)) };
}

const placeholderChips = (items, insert) => h('div', { class: 'sp-placeholders' }, items.map((p) => h('button', { type: 'button', class: 'chip-btn sp-ph', title: p.help, onClick: () => insert(p.key) },
  h('code', {}, p.key), h('small', { class: 'muted' }, p.help))));

function openPreview(res, label) {
  let view = 'prompt';
  const body = h('div', { class: 'sp-preview' });
  const draw = () => {
    const showTools = view === 'werkzeuge';
    clear(body,
      res.tools.length ? h('div', { class: 'segmented', role: 'tablist' },
        h('button', { type: 'button', class: showTools ? '' : 'active', onClick: () => { view = 'prompt'; draw(); } }, t('sysprompt.systempromptToken', { de: de(res.tokens) })),
        h('button', { type: 'button', class: showTools ? 'active' : '', onClick: () => { view = 'werkzeuge'; draw(); } }, t('sysprompt.werkzeugeToken', { toolsCount: res.tools.length, de: de(res.tools_tokens) }))) : null,
      h('p', { class: 'muted small' }, showTools
        ? t('sysprompt.dieseListeSchicktGis', { v1: res.tools_note || '' })
        : t('sysprompt.zeichenEtwaTokenPlatzhalter', { de: de(res.chars), de2: de(res.tokens) })),
      h('pre', { class: 'sp-pre' }, showTools ? res.tools_text : res.text));
  };
  draw();
  modal({
    title: t('sysprompt.soSiehtDasModell', { label }), wide: true, body,
    actions: [{ label: t('sysprompt.kopieren'), run: async () => { await navigator.clipboard?.writeText(view === 'werkzeuge' ? res.tools_text : res.text); toast(t('sysprompt.kopiert')); return false; } }, { label: t('common.close'), kind: 'primary' }],
  });
}

const safetyNote = () => h('p', { class: 'note' }, icon('shield', 14), h('span', {}, t('sysprompt.dieEingebautenRegelnQuellen')));

export async function renderSystemPromptTab(content) {
  const box = h('div', { class: 'sp-wrap' }, h('p', { class: 'muted' }, h('span', { class: 'spinner' }), t('sysprompt.systempromptWirdGeladen')));
  content.append(box);
  let data = await get('/systemprompt');
  let tools = null;  // erst beim Öffnen des Reiters laden – die Liste ist groß
  let section = 'grund';
  let current = data.active_variant;
  const drafts = {};  // ungespeicherte Entwürfe der Grundanweisung je Variante
  const body = h('div', { class: 'sp-body' });

  const sections = () => h('div', { class: 'segmented sp-sections', role: 'tablist', 'aria-label': t('sysprompt.bereich') },
    [['grund', t('sysprompt.grundanweisung')], ['bausteine', t('sysprompt.bausteine', { v1: data.blocks.length + data.computed.length })], ['werkzeuge', t('sysprompt.werkzeuge', { tools_count: data.tools_count })]].map(([id, text]) => h('button', {
      type: 'button', role: 'tab', class: section === id ? 'active' : '', 'aria-selected': section === id ? 'true' : 'false',
      onClick: () => { section = id; draw(); },
    }, text)));

  function previewButton(variantOf, textOf, label) {
    const btn = h('button', { class: 'btn', type: 'button' }, icon('eye', 15), t('sysprompt.vollstaendigeAnfrageAnsehen'));
    btn.addEventListener('click', async () => {
      btn.disabled = true;
      try { openPreview(await post('/systemprompt/vorschau', { variant: variantOf(), text: textOf() }), label); } catch (error) { toast(error.message, 'error'); }
      btn.disabled = false;
    });
    return btn;
  }

  // --- Grundanweisung --------------------------------------------------------------------------------------------
  function drawGrund() {
    const v = data.variants.find((item) => item.id === current);
    let ed;
    ed = editor({
      value: drafts[current] ?? v.template, original: v.template, customized: v.customized, rows: 22, max: data.max_chars, label: t('sysprompt.systemprompt', { label: v.label }),
      onSave: async (text) => {
        data = await put('/systemprompt', { variant: current, text });
        delete drafts[current];
        toast(data.customized ? t('sysprompt.systempromptGespeichertGiltAb') : t('sysprompt.gespeichertEntsprichtDerEingebauten'));
        draw();
      },
      onReset: async () => {
        if (!await confirmDialog(t('sysprompt.systempromptZuruecksetzen'), t('sysprompt.bekommtWiederDieEingebaute', { label: v.label }), t('sysprompt.zuruecksetzen'))) return;
        data = await put('/systemprompt', { variant: current, text: '' });
        delete drafts[current];
        toast(t('sysprompt.eingebauteFassungGiltWieder'));
        draw();
      },
      extra: [previewButton(() => current, () => ed.area.value, v.label)],
    });
    ed.area.addEventListener('input', () => { if (ed.area.value !== v.template) drafts[current] = ed.area.value; else delete drafts[current]; });
    const switcher = h('div', { class: 'segmented', role: 'tablist', 'aria-label': t('sysprompt.variante') }, data.variants.map((item) => h('button', {
      type: 'button', role: 'tab', class: item.id === current ? 'active' : '', 'aria-selected': item.id === current ? 'true' : 'false',
      onClick: () => { if (item.id !== current) { current = item.id; draw(); } },
    }, item.label, item.customized ? h('span', { class: 'sp-dot', title: t('sysprompt.angepasst') }) : null)));
    clear(body,
      h('section', { class: 'panel glass' },
        h('div', { class: 'sp-head' }, switcher, h('span', { class: `badge ${v.customized ? 'pending' : 'ok'}` }, v.customized ? t('sysprompt.angepasst') : t('sysprompt.standard')),
          v.id === data.active_variant ? h('span', { class: 'badge' }, icon('bolt', 12), t('sysprompt.geradeImEinsatz')) : null),
        h('p', { class: 'muted' }, v.help, v.customized && v.updated_at ? t('sysprompt.zuletztGeaendert', { updated_at: relTime(v.updated_at), v2: v.updated_by ? t('sysprompt.von', { updated_by: v.updated_by }) : '' }) : ''),
        ed.node),
      h('section', { class: 'panel glass' }, h('h3', {}, t('sysprompt.platzhalter')),
        h('p', { class: 'muted' }, t('sysprompt.gisSetztSieBei')),
        placeholderChips(data.placeholders, ed.insert)),
      h('section', { class: 'panel glass' }, h('h3', {}, t('sysprompt.kommtAusserdemDazu')),
        h('p', { class: 'muted' }, t('sysprompt.dieseTeileWechselnJe')),
        h('ul', { class: 'sp-auto' }, data.automatic.map((line) => h('li', {}, line))),
        h('p', { class: 'note' }, icon('info', 14), h('span', {}, t('sysprompt.derErsteAbsatzSagt'))),
        safetyNote()));
  }

  // --- Bausteine -------------------------------------------------------------------------------------------------
  function drawBausteine() {
    const blockPanel = (b) => {
      const ed = editor({
        value: b.text, original: b.text, customized: b.customized, rows: Math.min(14, Math.max(5, Math.ceil(b.text.length / 95) + b.text.split('\n').length)), max: 12000, label: b.label,
        onSave: async (text) => { data = await put('/systemprompt/baustein', { id: b.id, text }); toast(t('sysprompt.bausteinGespeichertGiltAb')); draw(); },
        onReset: async () => {
          if (!await confirmDialog(t('sysprompt.bausteinZuruecksetzen'), t('sysprompt.bekommtWiederDenEingebauten', { label: b.label }), t('sysprompt.zuruecksetzen'))) return;
          data = await put('/systemprompt/baustein', { id: b.id, text: '' }); toast(t('sysprompt.eingebauterTextGiltWieder')); draw();
        },
      });
      return h('section', { class: 'panel glass sp-block', dataset: { block: b.id } },
        h('div', { class: 'sp-block-head' }, h('h3', {}, b.label), h('span', { class: `badge ${b.customized ? 'pending' : 'ok'}` }, b.customized ? t('sysprompt.angepasst') : t('sysprompt.standard'))),
        h('p', { class: 'muted' }, b.when),
        b.placeholders.length ? placeholderChips(b.placeholders, ed.insert) : null,
        ed.node);
    };
    const computedPanel = (c) => h('section', { class: 'panel glass sp-block', dataset: { block: c.id } },
      h('div', { class: 'sp-block-head' }, h('h3', {}, c.label), h('span', { class: 'badge' }, icon('refresh', 12), t('sysprompt.wirdJeNachrichtBerechnet'))),
      h('p', { class: 'muted' }, c.when),
      c.example ? h('pre', { class: 'sp-pre sp-example' }, c.example) : null);
    clear(body,
      h('p', { class: 'note' }, icon('info', 14), h('span', {}, t('sysprompt.bausteineHaengtGisNur'))),
      h('h3', { class: 'sp-sub' }, t('sysprompt.aenderbareBausteine')), data.blocks.map(blockPanel),
      h('h3', { class: 'sp-sub' }, t('sysprompt.berechneteAbschnitte')), data.computed.map(computedPanel));
  }

  // --- Werkzeuge -------------------------------------------------------------------------------------------------
  let query = '';
  let onlyCustom = false;
  async function drawWerkzeuge() {
    if (!tools) {
      clear(body, h('p', { class: 'muted' }, h('span', { class: 'spinner' }), t('sysprompt.werkzeugeWerdenGeladen')));
      tools = (await get('/systemprompt/werkzeuge')).tools;
      if (section !== 'werkzeuge') return;
    }
    const list = h('div', { class: 'sp-tools' });
    const usable = tools.filter((tool) => tool.usable);
    const total = usable.reduce((sum, tool) => sum + tool.tokens, 0);
    const paramsTable = (tool) => (tool.params.length ? h('div', { class: 'table-wrap' }, h('table', { class: 'data compact sp-params' },
      h('thead', {}, h('tr', {}, h('th', {}, t('sysprompt.parameter')), h('th', {}, t('sysprompt.art')), h('th', {}, t('sysprompt.beschreibung')))),
      h('tbody', {}, tool.params.map((p) => h('tr', {},
        h('td', {}, h('code', {}, p.name), p.required ? h('span', { class: 'muted small' }, t('sysprompt.pflicht')) : null),
        h('td', { class: 'small' }, p.type || '–'),
        h('td', { class: 'small' }, p.description || '–', p.enum.length ? h('div', { class: 'muted small' }, t('sysprompt.werte'), p.enum.join(', ')) : null)))))) : h('p', { class: 'muted small' }, t('sysprompt.keineParameter')));
    const reopen = (name) => { const el = body.querySelector(`details[data-tool="${name}"]`); if (el) { el.open = true; el.scrollIntoView({ block: 'nearest' }); } };
    const toolItem = (tool) => {
      const details = h('details', { class: 'sp-tool', dataset: { tool: tool.name } });
      details.append(h('summary', {},
        h('span', { class: 'sp-tool-name' }, h('strong', {}, tool.label), h('code', { class: 'muted' }, tool.name)),
        tool.customized ? h('span', { class: 'badge pending' }, t('sysprompt.angepasst')) : null,
        tool.disabled ? h('span', { class: 'badge failed' }, t('sysprompt.ausgeschaltet')) : (!tool.usable ? h('span', { class: 'badge' }, t('sysprompt.nichtVerfuegbar')) : null),
        h('span', { class: 'muted small sp-tool-tokens' }, t('sysprompt.token', { de: de(tool.tokens) }))));
      details.addEventListener('toggle', () => {
        if (!details.open || details.dataset.built) return;
        details.dataset.built = '1';
        const after = async (res, text) => { tools = res.tools; toast(text); await drawWerkzeuge(); reopen(tool.name); };
        const ed = editor({
          value: tool.description, original: tool.description, customized: tool.customized, rows: Math.min(10, Math.max(3, Math.ceil(tool.description.length / 90))), max: 4000, label: t('sysprompt.beschreibung2', { name: tool.name }), mono: false,
          onSave: async (text) => after(await put('/systemprompt/werkzeug', { name: tool.name, text }), t('sysprompt.beschreibungGespeichertGiltAb')),
          onReset: async () => {
            if (!await confirmDialog(t('sysprompt.beschreibungZuruecksetzen'), t('sysprompt.bekommtWiederDieEingebaute2', { label: tool.label }), t('sysprompt.zuruecksetzen'))) return;
            await after(await put('/systemprompt/werkzeug', { name: tool.name, text: '' }), t('sysprompt.eingebauteBeschreibungGiltWieder'));
          },
        });
        details.append(h('div', { class: 'sp-tool-body' },
          h('span', { class: 'field-label' }, t('sysprompt.beschreibungFuerDasModell')), ed.node,
          tool.local_default ? h('p', { class: 'muted small' }, t('sysprompt.lokaleModelleBekommenOhne'), tool.local_default, '“') : null,
          h('span', { class: 'field-label' }, t('sysprompt.parameter')), paramsTable(tool),
          tool.disabled ? h('p', { class: 'note' }, icon('info', 14), h('span', {}, t('sysprompt.diesesWerkzeugIstUnter'))) : null));
      });
      return details;
    };
    const fill = () => {
      const needle = query.trim().toLowerCase();
      const shown = tools.filter((tool) => (!onlyCustom || tool.customized) && (!needle || `${tool.name} ${tool.label} ${tool.category} ${tool.description}`.toLowerCase().includes(needle)));
      const groups = {};
      shown.forEach((tool) => { (groups[tool.category] ||= []).push(tool); });
      clear(list, shown.length ? Object.entries(groups).map(([cat, items]) => [h('h4', { class: 'sub-head' }, `${cat} (${items.length})`), items.map(toolItem)]) : h('p', { class: 'muted' }, t('sysprompt.keinWerkzeugPasst')));
    };
    const search = h('input', { type: 'search', placeholder: t('sysprompt.werkzeugSuchen'), value: query, 'aria-label': t('sysprompt.werkzeugSuchen2'), onInput: (e) => { query = e.target.value; fill(); } });
    const customCount = tools.filter((tool) => tool.customized).length;
    clear(body,
      h('section', { class: 'panel glass' },
        h('p', { class: 'muted' }, t('sysprompt.nebenDemPromptBekommt', { usableCount: usable.length, de: de(total) })),
        h('div', { class: 'sp-tool-filter' }, search,
          h('div', { class: 'segmented' },
            h('button', { type: 'button', class: onlyCustom ? '' : 'active', onClick: () => { onlyCustom = false; drawWerkzeuge(); } }, t('sysprompt.alle')),
            h('button', { type: 'button', class: onlyCustom ? 'active' : '', onClick: () => { onlyCustom = true; drawWerkzeuge(); } }, t('sysprompt.angepasst2', { customCount }))))),
      list);
    fill();
  }

  function draw() {
    clear(box, sections(), body);
    if (section === 'grund') drawGrund();
    else if (section === 'bausteine') drawBausteine();
    else drawWerkzeuge().catch((error) => clear(body, h('p', { class: 'form-error' }, error.message)));
  }
  draw();
}
