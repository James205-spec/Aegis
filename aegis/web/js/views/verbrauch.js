// Verbrauch & Kosten (aegis/usage.py): Euro und Tokens je Anbieter, Modell, Bereich und Gerät, Tagesverlauf,
// Monatsbudget mit Warnung bei 80 % und 100 % (Mitteilung + Telegram), auf Wunsch Wechsel in den Lokal-Modus.
// i18n: all texts from the catalog
import { get, put } from '../api.js';
import { navigate } from '../app.js';
import { clear, h, icon, num, promptDialog, toast } from '../ui.js';
import { locale, t } from '../i18n.js';

function loadCss() {
  if (!document.getElementById('verbrauch-css')) {
    document.head.append(h('link', { id: 'verbrauch-css', rel: 'stylesheet', href: '/static/css/verbrauch.css' }));
  }
}

const eur = (value, digits = 2) => {
  if (value > 0 && value < 0.01 && digits <= 2) return `< ${(0.01).toLocaleString(locale())} €`;
  return `${(value || 0).toLocaleString(locale(), { minimumFractionDigits: digits, maximumFractionDigits: digits })} €`;
};
const tokens = (value) => {
  if (value >= 1_000_000) return t('usage.mio', { v1: (value / 1e6).toLocaleString(locale(), { maximumFractionDigits: 1 }) });
  if (value >= 1000) return t('usage.tsd', { v1: (value / 1000).toLocaleString(locale(), { maximumFractionDigits: 1 }) });
  return num(value);
};
const dayLabel = (iso) => new Date(`${iso}T12:00:00`).toLocaleDateString(locale(), { day: 'numeric', month: 'short' });
const monthLabel = (key) => {
  const [y, m] = key.split('-').map(Number);
  return new Date(y, m - 1, 15).toLocaleDateString(locale(), { month: 'long', year: 'numeric' });
};

/** Kosten je Tag als Säulen (eine Reihe, eine Achse), Tooltip je Säule. */
function dailyChart(series) {
  const W = 720; const H = 235; const padL = 46; const padB = 26; const padT = 10;
  const max = Math.max(...series.map((d) => d.eur), 0.0001);
  const nice = (() => { const p = 10 ** Math.floor(Math.log10(max)); return [1, 2, 2.5, 5, 10].map((f) => f * p).find((v) => v >= max) || max; })();
  const step = (W - padL) / series.length;
  const bw = Math.max(3, step - 2); // 2px Lücke zwischen den Säulen
  const y = (v) => padT + (H - padT - padB) * (1 - v / nice);
  const ns = 'http://www.w3.org/2000/svg';
  const el = (tag, attrs, ...kids) => { const n = document.createElementNS(ns, tag); Object.entries(attrs).forEach(([k, v]) => n.setAttribute(k, v)); kids.forEach((k) => n.append(k)); return n; };
  const svg = el('svg', { viewBox: `0 0 ${W} ${H}`, class: 'vb-chart', role: 'img', 'aria-label': t('usage.kostenJeTag') });
  [0, 0.5, 1].forEach((f) => {
    const v = nice * f;
    svg.append(el('line', { x1: padL, x2: W, y1: y(v), y2: y(v), class: 'vb-grid' }));
    svg.append(el('text', { x: padL - 8, y: y(v) + 4, class: 'vb-axis', 'text-anchor': 'end' }, eur(v, Number.isInteger(v) ? 0 : 2)));
  });
  const tip = h('div', { class: 'vb-tip', hidden: true });
  series.forEach((d, i) => {
    const x = padL + i * step + (step - bw) / 2;
    const top = y(d.eur);
    const height = Math.max(d.eur > 0 ? 2 : 0, H - padB - top);
    const r = Math.min(4, bw / 2, height);
    if (height > 0) {
      // nur oben gerundet, unten an der Grundlinie verankert
      const yb = H - padB; const yt = yb - height;
      svg.append(el('path', { class: 'vb-bar', d: `M${x},${yb} V${yt + r} Q${x},${yt} ${x + r},${yt} H${x + bw - r} Q${x + bw},${yt} ${x + bw},${yt + r} V${yb} Z` }));
    }
    if (d.local_tokens && !d.eur) svg.append(el('circle', { cx: x + bw / 2, cy: H - padB - 5, r: 2.5, class: 'vb-local-dot' }));
    const hit = el('rect', { x: padL + i * step, y: padT, width: step, height: H - padT - padB, class: 'vb-hit' });
    hit.addEventListener('mouseenter', () => {
      clear(tip, h('strong', {}, dayLabel(d.day)), h('span', {}, eur(d.eur, d.eur < 1 ? 4 : 2)),
        h('small', {}, t('usage.tokensUeberDieAPI', { tokens: tokens(d.tokens) })), d.local_tokens ? h('small', {}, `${tokens(d.local_tokens)} lokal`) : null);
      tip.hidden = false;
      tip.style.left = `${((padL + i * step + step / 2) / W) * 100}%`;
    });
    hit.addEventListener('mouseleave', () => { tip.hidden = true; });
    svg.append(hit);
    if (i % Math.ceil(series.length / 6) === 0 || i === series.length - 1) {
      svg.append(el('text', { x: x + bw / 2, y: H - 8, class: 'vb-axis', 'text-anchor': 'middle' }, dayLabel(d.day)));
    }
  });
  return h('div', { class: 'vb-chart-wrap' }, svg, tip);
}

/** Anteile als waagrechte Balken (eine Farbe = Betrag), Text in Textfarbe. */
function shareList(rows, { empty, value = (r) => r.eur, label = (r) => r.label, extra }) {
  const max = Math.max(...rows.map(value), 0);
  if (!rows.length) return h('p', { class: 'muted small' }, empty);
  return h('div', { class: 'vb-shares' }, rows.map((row) => h('div', { class: 'vb-share' },
    h('div', { class: 'vb-share-head' }, h('span', {}, label(row), row.local ? h('span', { class: 'chip vb-free' }, t('usage.lokalChip')) : null),
      h('strong', {}, row.local ? t('usage.tokens', { tokens: tokens(row.tokens_in + row.tokens_out) }) : eur(value(row)))),
    h('div', { class: 'vb-track' }, h('i', { style: { width: `${max ? Math.max(2, (value(row) / max) * 100) : 0}%` } })),
    extra ? h('small', { class: 'muted' }, extra(row)) : null)));
}

function budgetRing(percent) {
  const p = Math.min(100, percent || 0);
  const tone = percent >= 100 ? 'over' : percent >= 80 ? 'near' : 'ok';
  const c = 2 * Math.PI * 42;
  return h('div', { class: `vb-ring ${tone}`, html: `<svg viewBox="0 0 100 100" aria-hidden="true"><circle cx="50" cy="50" r="42" class="vb-ring-track"/><circle cx="50" cy="50" r="42" class="vb-ring-value" stroke-dasharray="${(p / 100) * c} ${c}"/></svg>` },
    h('div', { class: 'vb-ring-text' }, h('strong', {}, `${Math.round(percent || 0)} %`), h('small', {}, t('usage.used'))));
}


// An amount as the user would type it in their language, without thousands separators (12,5 or 12.5)
const plainAmount = (value) => Number(value).toLocaleString(locale(), { useGrouping: false, maximumFractionDigits: 6 });

// Reads an amount typed as "1.234,50" (German) or "1,234.50" / "12.50" (English): the separator that comes last is the
// decimal point; a lone separator followed by exactly three digits is a thousands separator in the current language.
export function parseAmount(text) {
  const s = String(text).trim().replace(/[\s€]/g, '');
  const lastDot = s.lastIndexOf('.'), lastComma = s.lastIndexOf(',');
  let decimal = null;
  if (lastDot >= 0 && lastComma >= 0) decimal = lastDot > lastComma ? '.' : ',';
  else if (lastDot >= 0 || lastComma >= 0) {
    const sep = lastDot >= 0 ? '.' : ',';
    const thousands = locale().startsWith('de') ? '.' : ',';
    decimal = sep === thousands && /^\d{1,3}([.,]\d{3})+$/.test(s) ? null : sep;
  }
  const clean = decimal === null ? s.replace(/[.,]/g, '') : s.replace(decimal === '.' ? /,/g : /\./g, '').replace(',', '.');
  return Number(clean);
}
export async function renderVerbrauch(main, query) {
  loadCss();
  let month = query?.get?.('monat') || '';
  const page = h('div', { class: 'page vb-page' });
  clear(main, page);

  async function load() {
    const data = await get(`/verbrauch${month ? `?monat=${month}` : ''}`);
    if (page.isConnected) draw(data);
  }

  function draw(data) {
    const monthSel = h('select', { 'aria-label': t('usage.monat'), onChange: (e) => { month = e.target.value; navigate(`#/verbrauch?monat=${month}`); } },
      data.months.map((m) => h('option', { value: m, selected: m === data.month }, monthLabel(m))));
    const budgetInput = h('input', { type: 'text', inputmode: 'decimal', value: data.budget_eur ? plainAmount(data.budget_eur) : '', placeholder: t('usage.budgetPlaceholder') });
    const actionSel = h('select', {}, h('option', { value: 'warnen', selected: data.budget_action !== 'lokal' }, t('usage.nurWarnen')),
      h('option', { value: 'lokal', selected: data.budget_action === 'lokal' }, t('usage.lokalModusEinschalten')));
    const saveBudget = async () => {
      const amount = parseAmount(budgetInput.value || '0');
      if (!Number.isFinite(amount) || amount < 0) { toast(t('usage.bitteEinenBetragIn'), 'error'); return; }
      try { draw(await put('/verbrauch', { budget_eur: amount, action: actionSel.value })); toast(t('usage.monatsbudgetGespeichert'), 'success'); } catch (error) { toast(error.message, 'error'); }
    };
    const editPrice = async (model) => {
      const current = (data.custom_prices[model.key.toLowerCase()] || model.price).map(plainAmount).join(' / ');
      const value = await promptDialog(t('usage.preisFuer', { label: model.label }), t('usage.euroJe1Mio'), current);
      if (value === null) return;
      const prices = { ...data.custom_prices };
      if (!value.trim()) delete prices[model.key.toLowerCase()];
      else {
        const parts = value.split('/').map((v) => parseAmount(v.trim()));
        if (parts.length !== 2 || parts.some((v) => !Number.isFinite(v))) { toast(t('usage.bitteZweiZahlenWie'), 'error'); return; }
        prices[model.key.toLowerCase()] = parts;
      }
      try { draw(await put('/verbrauch', { prices })); toast(t('usage.preisGespeichert'), 'success'); } catch (error) { toast(error.message, 'error'); }
    };
    const paid = data.models.filter((m) => !m.local);
    const local = data.models.filter((m) => m.local);
    clear(page,
      h('div', { class: 'page-head' },
        h('div', {}, h('h1', {}, t('usage.verbrauchKosten')),
          h('p', { class: 'muted' }, t('usage.wasDieKIKostet')),
          data.source === 'pi' ? h('p', { class: 'vb-source' }, icon('check', 13), t('usage.vomPiGerechnetMac'))
            : data.source === 'lokal' ? h('p', { class: 'vb-source warn' }, icon('alert', 13), t('usage.piGeradeNichtErreichbar'))
              : null),
        h('div', { class: 'vb-head-actions' }, monthSel,
          h('button', { class: 'btn', type: 'button', title: t('usage.neuLaden'), onClick: load }, icon('refresh', 15)))),
      h('div', { class: 'vb-kpis' },
        h('div', { class: 'vb-kpi glass hero' }, h('span', { class: 'kpi-label' }, data.current ? t('usage.kostenDiesenMonat') : t('usage.kosten', { month_label: data.month_label })),
          h('strong', { class: 'vb-hero' }, eur(data.total_eur)),
          h('small', { class: 'muted' }, t('usage.kiAufrufeTokensUeber', { calls: num(data.calls), tokens: tokens(data.cloud_tokens) }))),
        h('div', { class: 'vb-kpi glass' }, h('span', { class: 'kpi-label' }, t('usage.hochrechnung')),
          h('strong', {}, data.forecast_eur !== null ? eur(data.forecast_eur) : '–'),
          h('small', { class: 'muted' }, data.current ? (data.forecast_eur !== null ? t('usage.bisMonatsendeBeimJetzigen') : t('usage.abDem3Tag')) : t('usage.abgeschlossenerMonat'))),
        h('div', { class: 'vb-kpi glass' }, h('span', { class: 'kpi-label' }, t('usage.lokalErledigt')),
          h('strong', {}, tokens(data.local_tokens)),
          h('small', { class: 'muted' }, data.local_tokens ? t('usage.tokensBeiMistralEtwa', { eur: eur(data.saved_eur) }) : t('usage.tokensNochNichtsLokal'))),
        h('div', { class: 'vb-kpi glass' }, h('span', { class: 'kpi-label' }, t('usage.kiModus')),
          h('strong', {}, data.mode === 'lokal' ? t('usage.lokal') : 'API'),
          h('small', { class: 'muted' }, data.mode === 'lokal' ? t('usage.keineAPIKostenFuer') : t('usage.antwortenUeberDenKI')))),
      h('div', { class: 'vb-grid-2' },
        h('section', { class: 'glass vb-card' },
          h('div', { class: 'vb-card-head' }, h('h2', {}, t('usage.kostenJeTag')), h('span', { class: 'muted small' }, t('usage.letzte30Tage'))),
          dailyChart(data.series),
          h('p', { class: 'muted small' }, t('usage.punkteAnDerGrundlinie'))),
        h('section', { class: 'glass vb-card vb-budget' },
          h('div', { class: 'vb-card-head' }, h('h2', {}, t('usage.monatsbudget'))),
          data.budget_eur ? h('div', { class: 'vb-budget-top' }, budgetRing(data.budget_percent),
            h('div', {}, h('strong', {}, t('usage.ofBudget', { total: eur(data.total_eur), budget: eur(data.budget_eur) })),
              h('p', { class: 'muted small' }, data.budget_percent >= 100 ? t('usage.budgetAufgebraucht') : t('usage.nochFrei', { eur: eur(Math.max(0, data.budget_eur - data.total_eur)) }))))
            : h('p', { class: 'muted small' }, t('usage.nochKeinBudgetMit')),
          h('div', { class: 'vb-budget-form' },
            h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('usage.budgetMonat')), budgetInput),
            h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('usage.bei100')), actionSel),
            h('button', { class: 'btn primary', type: 'button', onClick: saveBudget }, icon('check', 15), t('common.save'))),
          h('p', { class: 'muted small' }, t('usage.perTelegramKostenZeigt')))),
      h('div', { class: 'vb-grid-3' },
        h('section', { class: 'glass vb-card' }, h('h2', {}, t('usage.nachAnbieter')),
          shareList(data.providers, { empty: t('usage.nochKeineKIAufrufe') })),
        h('section', { class: 'glass vb-card' }, h('h2', {}, t('usage.nachBereich')),
          shareList(data.areas.filter((a) => !a.local), { empty: t('usage.nochKeineKosten'), extra: (r) => t('usage.aufrufe', { calls: num(r.calls) }) })),
        h('section', { class: 'glass vb-card' }, h('h2', {}, t('usage.nachGeraet')),
          shareList(data.devices, { empty: t('usage.nochKeineKIAufrufe2'), label: (r) => (r.key === 'hier' ? t('usage.diesesGeraet') : t('usage.geraet', { slice: r.key.slice(0, 8) })), extra: (r) => t('usage.aufrufe', { calls: num(r.calls) }) }))),
      h('section', { class: 'glass vb-card' },
        h('div', { class: 'vb-card-head' }, h('h2', {}, t('usage.modelle')), h('span', { class: 'muted small' }, t('usage.preisInJe1'))),
        paid.length || local.length ? h('div', { class: 'vb-table-wrap' }, h('table', { class: 'vb-table' },
          h('thead', {}, h('tr', {}, [t('usage.modell'), t('usage.aufrufe2'), t('usage.eingabe'), t('usage.ausgabe'), t('usage.preis'), t('usage.kosten2')].map((label) => h('th', {}, label)))),
          h('tbody', {}, [...paid, ...local].map((m) => h('tr', {},
            h('td', {}, h('strong', {}, m.label), h('small', { class: 'muted' }, m.local ? 'lokal' : (data.providers.find((p) => p.key === m.provider)?.label || m.provider))),
            h('td', {}, num(m.calls)), h('td', {}, tokens(m.tokens_in)), h('td', {}, tokens(m.tokens_out)),
            h('td', {}, m.local ? '–' : h('button', { class: `link vb-price ${m.price_known ? '' : 'guess'}`, type: 'button', title: m.price_known ? t('usage.preisAendern') : t('usage.unbekanntesModellGeschaetztPreis'), onClick: () => editPrice(m) },
              `${m.price.map((v) => v.toLocaleString(locale(), { maximumFractionDigits: 2 })).join(' / ')}`, m.price_known ? null : t('usage.geschaetzt'))),
            h('td', {}, h('strong', {}, m.local ? '0 €' : eur(m.eur, m.eur > 0 && m.eur < 0.1 ? 4 : 2))))))))
          : h('p', { class: 'muted small' }, t('usage.sobaldGisEineKI')),
        data.estimated_share ? h('p', { class: 'muted small' }, icon('info', 13), t('usage.beiDerAufrufeHat', { estimated_share: data.estimated_share })) : null));
  }

  await load();
}
