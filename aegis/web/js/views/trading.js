// Trading-Seite (2026-12-10): Sniper für Meme-Coins mit Scam-Prüfung, Grenzen, vielen Graphen und Probeläufen.
// Unterseiten: #/trading (Übersicht, ?lauf=…), #/trading/einstellungen, #/trading/probelauf, #/trading/wale (0.78.0).
// Lockern und echten Handel freischalten braucht das Anmeldepasswort (Tresor) – das prüft der Server, nicht diese Seite.
// i18n: all texts from the catalog
import { ApiError, del, get, post, put } from '../api.js';
import { navigate } from '../app.js';
import { brandIcon } from '../brand-icons.js';
import { onLongPress } from '../native.js';
import { actionSheet, clear, confirmDialog, field, h, icon, modal, relTime, toast, whenDropdownsClosed } from '../ui.js';
import { donut, equityChart, gauge, hbars, legend, pnlBars, positionBar, signed, stackedBars, tempoBars, timeline, usd } from '../trading-charts.js';
import { unlockVault, withVault } from './skills-tresor.js';
import { lazy, locale, t, tn } from '../i18n.js';

const C = { gekauft: 'var(--series-1)', abgelehnt: 'var(--series-2)', ausgelassen: 'var(--series-7)', gesperrt: 'var(--series-4)', fehler: 'var(--series-5)' };
const DECISION = lazy(() => ({ gekauft: t('trading.gekauft'), abgelehnt: t('trading.scamPruefungAbgelehnt'), ausgelassen: t('trading.kiRegelAusgelassen'), gesperrt: t('trading.grenzeErreicht'), fehler: t('trading.fehler') }));
const AMPEL = { gruen: 'ok', gelb: 'mid', rot: 'bad' };
const ART = lazy(() => ({ tot: t('trading.stirbtAufDerKurve'), rug: t('trading.rugPull'), grad_rug: t('trading.graduiertDannRug'), graduiert: t('trading.graduiert'), rakete: t('trading.rakete5NachGraduierung'),
  normal: t('trading.normalerCoin'), flach: t('trading.flacherCoin'), honeypot: t('trading.honeypot'), dump: t('trading.entwicklerAbverkauf'), mint: t('trading.mintFalle') }));
const ART_BAD = ['rug', 'grad_rug', 'honeypot', 'dump', 'mint'];
const STRAT = lazy(() => ({ snipe: t('trading.sniper'), momentum: t('trading.schwung'), copy: t('trading.walSignal'), '': t('trading.regeln') }));
const WAL = lazy(() => ({ folgen: t('trading.followsAuto'), folgen_hand: t('trading.folgtVonDir'), beobachten: t('trading.watched'), gesperrt: t('trading.gesperrtLockvogelSchlecht'), gesperrt_hand: t('trading.gesperrtVonDir') }));
const KEY_LABEL = lazy(() => ({ 'strategie.min_kurve_pct': t('trading.schwungKurveAb'), 'strategie.max_kurve_pct': t('trading.schwungKurveBis'), 'strategie.min_tempo_30s': t('trading.schwungTempo30S'),
  'strategie.min_kaeufer_1m': t('trading.schwungNeueKaeuferMin'), 'strategie.max_verkauf_pct': t('trading.schwungVerkaeufeHoechstens'), 'strategie.max_alter_s': t('trading.schwungAlterHoechstens'),
  'strategie.snipe': t('trading.sniper'), 'strategie.copy': t('trading.walSignal'), 'strategie.copy_min_t': t('trading.walBelegTWert'), 'strategie.copy_max_anstieg_pct': t('trading.walHoechstensSchonGestiegen'),
  stop_loss_pct: t('trading.stopLoss'), take_profit_pct: t('trading.takeProfit'), tp_anteil_pct: t('trading.beimTakeProfitVerkaufen'), trailing_pct: t('trading.nachlaufStopp'), trailing_ab_pct: t('trading.nachlaufStoppAb'),
  zeit_stopp_s: t('trading.zeitStoppNach'), zeit_stopp_min_pct: t('trading.zeitStoppMindestensIm'), migration_verkauf_pct: t('trading.beiGraduierungVerkaufen'), prioritaet_sol: t('trading.prioritaetsgebuehr'),
  slippage_pct: t('trading.schlupfHoechstens'), 'filter.max_cluster_pct': t('trading.groessterWalletVerbundHoechstens'), 'filter.max_verbunden_pct': t('trading.verbundeneWalletsHoechstens'),
  'filter.max_wash': t('trading.ueberweisungenZwischenHaltern'), 'filter.max_bundle_wallets': t('trading.kaeuferImErstellungsblock'), 'signale.nur_mit_signal': t('trading.nurMitSignal') }));
const fmtVal = (v) => (typeof v === 'boolean' ? (v ? 'an' : 'aus') : String(v).replace('.', ','));
const pct = (v, d = 0) => `${(v ?? 0).toLocaleString(locale(), { maximumFractionDigits: d })} %`;
const time = (ts) => new Date(ts * 1000).toLocaleString(locale(), { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });

function tabs(active) {
  const items = [['', t('trading.uebersicht'), 'chart'], ['einstellungen', t('trading.grenzen'), 'settings'], ['probelauf', t('trading.probelaeufe'), 'flask'], ['wale', t('trading.wale'), 'eye']];
  const nav = h('nav', { class: 'tr-tabs' }, items.map(([key, label, ico]) => h('a', { class: `tr-tab ${active === key ? 'active' : ''}`, href: `#/trading${key ? `/${key}` : ''}` }, icon(ico, 15), label)));
  requestAnimationFrame(() => { const a = nav.querySelector('.active'); if (a && a.offsetLeft + a.offsetWidth > nav.clientWidth) nav.scrollLeft = a.offsetLeft - 8; });
  return nav;
}

function modePills(data) {
  const cfg = data.einstellungen;
  const echt = cfg.handel === 'echt';
  return h('div', { class: 'tr-pills' },
    h('span', { class: `sk-pill ${echt ? 'bad' : 'ok'}` }, h('i'), echt ? t('trading.echtesGeld') : t('trading.papiergeld')),
    h('span', { class: 'sk-pill mid' }, icon(cfg.quelle === 'uebung' ? 'flask' : 'globe', 12), echt ? t('trading.echterMarkt') : cfg.quelle === 'uebung' ? t('trading.uebungsmarkt') : t('trading.echterMarkt')),
    h('span', { class: `sk-pill ${cfg.aktiv ? 'ok' : 'mid'}` }, h('i', { class: cfg.aktiv ? 'tr-pulse' : '' }), cfg.aktiv ? t('trading.sniperLaeuft') : t('trading.sniperAus')),
    cfg.modell && cfg.ki_an ? h('span', { class: 'sk-pill mid' }, icon('cpu', 12), cfg.modell.split(':').slice(1).join(':')) : h('span', { class: 'sk-pill mid' }, icon('list', 12), t('trading.nurRegeln')));
}

function kpi(label, value, sub, cls = '') {
  return h('div', { class: `tr-kpi ${cls}` }, h('small', {}, label), h('strong', {}, value), sub ? h('span', { class: 'muted' }, sub) : null);
}

function panel(title, body, { wide = false, sub = '', cls = '' } = {}) {
  return h('section', { class: `panel glass tr-panel ${wide ? 'wide' : ''} ${cls}` }, h('div', { class: 'tr-panel-head' }, h('h2', {}, title), sub ? h('span', { class: 'muted small' }, sub) : null), body);
}

export async function renderTrading(main, parts = [], query = null) {
  const sub = parts[0] || '';
  if (sub === 'einstellungen') return renderSettings(main);
  if (sub === 'probelauf') return renderProbe(main);
  if (sub === 'wale') return renderWhales(main);
  return renderOverview(main, query);
}

// --- Übersicht -------------------------------------------------------------------------------------------------------
async function renderOverview(main, query) {
  const lauf = query?.get?.('lauf') || '';
  let data = await get(`/trading${lauf ? `?lauf=${encodeURIComponent(lauf)}` : ''}`);
  const page = h('div', { class: 'page tr-page' });
  let timer = null;
  const draw = () => {
    const cfg = data.einstellungen; const d = data.daten; const st = d.statistik; const k = d.konto;
    const probe = d.lauf.startsWith('probe');
    const closed = d.positionen.filter((p) => p.status === 'geschlossen').slice().reverse();
    const open = d.positionen.filter((p) => p.status !== 'geschlossen');
    const result = probe ? st.ergebnis_usd : k.wert_usd - d.start_usd;
    const runSelect = h('select', { class: 'tr-run-select', 'aria-label': t('trading.laufWaehlen'), onChange: (e) => navigate(`#/trading${e.target.value ? `?lauf=${e.target.value}` : ''}`) },
      h('option', { value: '' }, t('trading.aktuell', { v1: data.status.lauf === 'echt' ? t('trading.echterHandel') : data.status.lauf === 'papier-uebung' ? t('trading.papierUebungsmarkt') : t('trading.papierEchterMarkt') })),
      data.laeufe.filter((r) => r.id !== data.status.lauf).map((r) => h('option', { value: r.id, selected: r.id === d.lauf }, `${r.name}${r.art === 'probe' ? ` · ${signed(r.ergebnis?.ergebnis_usd || 0)}` : ''}`)));
    const startStop = cfg.aktiv
      ? h('button', { class: 'btn danger', type: 'button', onClick: async () => { await post('/trading/stopp'); toast(t('trading.sniperGestoppt')); refresh(); } }, icon('stop', 16), t('trading.stoppen'))
      : h('button', { class: 'btn primary', type: 'button', onClick: async () => {
        if (cfg.handel === 'echt' && !await confirmDialog(t('trading.mitEchtemGeldStarten'), t('trading.einsatzJeTradeGeldgrenze', { usd: usd(cfg.einsatz_usd), usd2: usd(cfg.budget_usd), usd3: usd(cfg.tagesverlust_usd) }), t('trading.starten'))) return;
        try { await post('/trading/start'); toast(t('trading.sniperLaeuft2')); refresh(); } catch (error) { toast(error.message, 'error'); }
      } }, icon('play', 16), t('trading.sniperStarten'));
    const reasons = Object.entries(st.gruende || {}).sort((a, b) => b[1] - a[1]).map(([label, value]) => ({ label, value,
      color: /Stop-Loss|Rug|Honeypot|abgeschrieben/.test(label) ? 'var(--danger)' : /Take-Profit|Nachlauf/.test(label) ? 'var(--ok)' : 'var(--series-7)' }));
    const decisions = Object.entries(d.entscheidungen || {}).map(([key, value]) => ({ label: DECISION[key] || key, value, color: C[key] || 'var(--series-6)' }))
      .sort((a, b) => b.value - a.value);
    // Zeichenbreite = echte Kachelbreite (Schrift in den Graphen bleibt so überall ~11 px)
    const avail = (main.clientWidth || window.innerWidth) - (window.innerWidth < 760 ? 34 : 110);
    const wideW = window.innerWidth < 760 ? null : Math.max(320, avail - 34);
    const halfW = window.innerWidth < 860 ? wideW : Math.max(300, (avail - 14) / 2 - 34);
    const arten = d.ergebnis?.arten ? Object.entries(d.ergebnis.arten).sort((a, b) => b[1].gesehen - a[1].gesehen) : [];
    clear(page,
      probe ? h('a', { class: 'back', href: '#/trading/probelauf' }, icon('chevron', 14), t('trading.probelaeufe')) : null,
      h('div', { class: 'page-head' }, h('div', {}, h('h1', {}, t('trading.trading')), h('p', { class: 'muted' }, probe ? d.lauf_name : t('trading.memeCoinSniperMit'))),
        h('div', { class: 'tr-head-actions' }, probe ? h('a', { class: 'btn ghost', href: '#/trading' }, icon('trend', 14), t('trading.zumAktuellenLauf')) : startStop)),
      tabs(''),
      h('div', { class: 'tr-bar' }, modePills(data), runSelect),
      data.notaus ? h('p', { class: 'note bad' }, icon('stop', 14), t('trading.derGeldNotausIst')) : null,
      data.status.fehler ? h('p', { class: 'note bad' }, icon('alert', 14), data.status.fehler) : null,
      !data.status.server ? h('p', { class: 'note' }, icon('server', 14), t('trading.gehandeltWirdNurAuf')) : null,
      !probe && data.abweichungen?.length ? recoBanner(data, refresh) : null,
      cfg.handel !== 'echt' && !probe ? h('p', { class: 'note' }, icon('shield', 14), t('trading.papierhandelGisHandeltNur')) : null,
      h('div', { class: 'tr-kpis' },
        kpi(t('trading.kontowert'), usd(probe ? st.wert_usd : k.wert_usd), t('trading.start', { usd: usd(d.start_usd, 0) })),
        kpi(t('trading.ergebnis'), signed(result), pct((result / (d.start_usd || 1)) * 100, 1), result >= 0 ? 'up' : 'down'),
        kpi(probe ? t('trading.trades') : t('trading.heute'), probe ? String(st.trades) : signed(k.heute_usd), probe ? t('trading.gewinnerVerlierer', { gewinner: st.gewinner, verlierer: st.verlierer }) : t('trading.limit', { usd: usd(cfg.tagesverlust_usd, 0) }), probe ? '' : k.heute_usd >= 0 ? 'up' : 'down'),
        kpi(t('trading.trefferquote'), pct(st.trefferquote), `Ø ${signed(st.schnitt_gewinn_usd)} / ${signed(st.schnitt_verlust_usd)}`),
        kpi(t('trading.offenePositionen'), `${k.offen} / ${cfg.max_offen}`, t('trading.imMarkt', { usd: usd(k.investiert_usd) })),
        kpi(t('trading.groessterRueckgang'), pct(st.max_drawdown_pct, 1), t('trading.vomHoechststand'), st.max_drawdown_pct > 25 ? 'down' : '')),
      h('div', { class: 'tr-grid' },
        panel(t('trading.kontowert'), equityChart(d.verlauf, d.start_usd, { width: wideW }), { wide: true, sub: t('trading.freiOffenePositionenZum') }),
        panel(t('trading.ergebnisJeTrade'), pnlBars(closed.slice(-80).map((p) => ({ value: p.pnl_usd, title: `${p.symbol} · ${time(p.geschlossen)}`,
          lines: [p.grund, t('trading.einsatzSicherheit', { usd: usd(p.einsatz_usd), sicherheit: p.sicherheit }), p.signal ? t('trading.signal', { signal: p.signal }) : t('trading.ohneSignal')] })), { width: wideW }), { wide: true, sub: closed.length > 80 ? t('trading.dieLetzten80') : t('trading.closedCount', { n: closed.length }) }),
        panel(t('trading.grenzenWieVielIst'), h('div', { class: 'tr-gauges' },
          gauge(k.investiert_usd, cfg.budget_usd, { label: t('trading.geldgrenze'), text: t('trading.xOfY', { x: usd(k.investiert_usd), y: usd(cfg.budget_usd, 0) }) }),
          gauge(Math.max(-k.heute_usd, 0), cfg.tagesverlust_usd, { label: t('trading.tagesverlust'), text: t('trading.xOfY', { x: usd(Math.max(-k.heute_usd, 0)), y: usd(cfg.tagesverlust_usd, 0) }) }),
          gauge(k.offen, cfg.max_offen, { label: t('trading.positionen'), text: t('trading.xOfY', { x: k.offen, y: cfg.max_offen }) }),
          gauge(k.stunde, cfg.max_trades_stunde, { label: t('trading.kaeufeJeStunde'), text: t('trading.xOfY', { x: k.stunde, y: cfg.max_trades_stunde }) })), { sub: t('trading.imCodeErzwungen') }),
        panel(t('trading.wasMitDenKandidaten'), donut(decisions, { center: String(st.kandidaten), sub: t('trading.geprueft') })),
        panel(t('trading.scamPruefungSicherheitswert'), stackedBars(d.sicherheit_verteilung, [
          { key: 'abgelehnt', label: t('trading.rejected'), color: C.abgelehnt }, { key: 'ausgelassen', label: t('trading.skippedLocked'), color: C.ausgelassen },
          { key: 'gekauft', label: t('trading.bought'), color: C.gekauft }], { xLabel: (b) => `${b.von}`, label: t('trading.sicherheitswertDerKandidaten'), width: halfW }), { sub: t('trading.kaufErstAb', { min_sicherheit: cfg.filter.min_sicherheit }) }),
        panel(t('trading.warumVerkauftWurde'), hbars(reasons), { sub: t('trading.stopLossTakeProfit', { stop_loss_pct: cfg.stop_loss_pct, take_profit_pct: cfg.take_profit_pct }) }),
        arten.length ? panel(t('trading.uebungsmarktWasSteckteWirklich'), h('div', {},
          hbars(arten.map(([art, v]) => ({ label: `${ART[art] || art} (${v.gesehen})`, value: v.gekauft,
            color: ART_BAD.includes(art) ? 'var(--danger)' : art === 'rakete' ? 'var(--ok)' : 'var(--series-1)' }))),
          h('p', { class: 'muted small' }, t('trading.zahlInKlammernSo'))), { sub: t('trading.nurImProbelaufSichtbar') }) : null,
        panel(t('trading.tempoSniperGegenMensch'), tempoBars([
          { label: t('trading.sniper'), ...data.tempo_ohne_ki, gesamt: data.tempo_ohne_ki.kauf_s + data.tempo_ohne_ki.kette_s },
          cfg.ki_an && cfg.modell ? { label: t('trading.schwungMitKI'), ...data.tempo, gesamt: data.tempo.kauf_s + data.tempo.kette_s } : null].filter(Boolean), data.tempo.mensch_s),
          { sub: t('trading.transaktionLandetImBlock', { slots: data.tempo.slots, pct: pct(data.tempo.fehlquote * 100) }) }),
        panel(t('trading.ergebnisJeEinstiegsart'), Object.keys(st.strategien || {}).length
          ? h('div', {}, hbars(Object.entries(st.strategien).map(([key, v]) => ({ label: t('trading.vonImPlus', { v1: STRAT[key] || key, gewinner: v.gewinner, trades: v.trades }), value: Math.abs(v.ergebnis_usd),
            color: v.ergebnis_usd >= 0 ? 'var(--ok)' : 'var(--danger)' })), { format: (v) => usd(v) }), legend([{ label: t('trading.gewinn'), color: 'var(--ok)' }, { label: t('trading.verlust'), color: 'var(--danger)' }]))
          : h('p', { class: 'muted' }, t('trading.nochKeineAbgeschlossenenTrades')), { sub: t('trading.sniperKurvenSchwungWal') }),
        panel(t('trading.warumAbgelehntWurde'), d.ablehnungen?.length ? hbars(d.ablehnungen.map((r) => ({ label: r.grund, value: r.anzahl,
          color: /Verbund|verbunden|Ketten|Erstellungsblock|Überweis/.test(r.grund) ? 'var(--series-2)' : 'var(--series-7)' })))
          : h('p', { class: 'muted' }, t('trading.nochNichtsAbgelehnt')), { sub: t('trading.farbigKettenScanVerbundene') }),
        panel(t('trading.walRadar'), whaleList((data.wale || []).slice(0, 5), null, d.lauf, true), { sub: t('trading.frueheKaeuferNachJedem') }),
        panel(t('trading.postsUndKaeufe'), timeline(d.signale, d.positionen, { width: wideW }), { wide: true, sub: t('trading.watchedAccounts', { accounts: cfg.signale.x_konten.map((x) => `@${x}`).join(', ') }) }),
        d.tage.length > 1 ? panel(t('trading.ergebnisJeTag'), pnlBars(d.tage.map((item) => ({ value: item.pnl_usd, title: new Date(`${item.tag}T12:00`).toLocaleDateString(locale()) })), { label: t('trading.ergebnisJeTag'), height: 160, width: wideW }), { wide: true }) : null,
        panel(t('trading.positionen2', { v1: open.length ? t('trading.offen', { openCount: open.length }) : '' }), positionsList(d.positionen.slice(0, 30), cfg, refresh), { wide: true, sub: t('trading.langeDrueckenVerkaufen') }),
        panel(t('trading.neuesteKandidaten'), candidatesList(d.kandidaten.slice(0, 25)), { wide: true }),
        panel(t('trading.ereignisse'), h('ul', { class: 'tr-events' }, d.ereignisse.length ? d.ereignisse.slice(0, 30).map((e) => h('li', { class: `art-${e.art}` },
          h('span', { class: 'tr-ev-icon' }, icon({ kauf: 'plus', verkauf: 'check', signal: 'bell', grenze: 'shield', sperre: 'lock', fehler: 'alert' }[e.art] || 'info', 14)),
          h('div', {}, h('p', {}, e.text), h('small', { class: 'muted' }, time(e.ts))))) : h('li', { class: 'muted' }, t('trading.nochNichtsPassiert'))), { wide: true })));
  };
  async function refresh() {
    data = await get(`/trading${lauf ? `?lauf=${encodeURIComponent(lauf)}` : ''}`);
    whenDropdownsClosed(draw);
  }
  draw();
  clear(main, page);
  timer = setInterval(() => { if (data.einstellungen.aktiv && !lauf && document.visibilityState === 'visible') refresh().catch(() => {}); }, 10000);
  return () => clearInterval(timer);
}

function recoBanner(data, refresh) {
  const n = data.abweichungen.length;
  return h('div', { class: 'note tr-reco-bar' }, icon('spark', 14),
    h('p', {}, h('strong', {}, t('trading.neueEmpfohleneWerte')), tn('trading.regelWeichVonDer', n, { v4: KEY_LABEL[data.abweichungen[0].schluessel] || data.abweichungen[0].schluessel, fmtVal: fmtVal(data.abweichungen[0].aktuell), fmtVal6: fmtVal(data.abweichungen[0].empfohlen) })),
    h('button', { class: 'btn small primary', type: 'button', onClick: async () => {
      try { const res = await withVault(() => post('/trading/empfohlen')); if (res) { toast(t('trading.empfohleneWerteUebernommen')); refresh(); } } catch (error) { toast(error.message, 'error'); }
    } }, icon('check', 14), t('trading.uebernehmen')));
}

function whaleList(rows, after, lauf, compact = false) {
  if (!rows.length) return h('div', {}, h('p', { class: 'muted' }, t('trading.nochKeineWalletsGefunden')),
    compact ? h('a', { class: 'btn small ghost', href: '#/trading/wale' }, icon('eye', 14), t('trading.walRadarOeffnen')) : null);
  const list = h('ul', { class: 'tr-whales' }, rows.map((w) => {
    const li = h('li', { class: `tr-whale ${w.status}` },
      h('span', { class: 'tr-whale-icon' }, icon(w.status.startsWith('folgen') ? 'eye' : w.status.startsWith('gesperrt') ? 'lock' : 'user', 16)),
      h('div', { class: 'tr-whale-main' }, h('code', {}, w.adresse),
        h('p', { class: 'muted small' }, t('trading.tradesTLockvogel', { v1: WAL[w.status] || w.status, trades: w.trades, replace: String(w.t ?? 0).replace('.', ','), pct: pct(w.lockvogel_pct), v5: w.unsere_n ? t('trading.unsereKopien', { pct: pct(w.unsere_pct, 1) }) : '' }))),
      h('div', { class: 'tr-whale-side' }, h('strong', { class: (w.kopie_pct || 0) >= 0 ? 'up' : 'down' }, `${(w.kopie_pct || 0) >= 0 ? '+' : ''}${pct(w.kopie_pct, 1)}`), h('small', { class: 'muted' }, t('trading.kopiert'))));
    if (!compact && after) {
      onLongPress(li, () => actionSheet({ title: `${w.adresse.slice(0, 4)}…${w.adresse.slice(-4)}`, actions: [
        { label: t('trading.folgenKaeufeKaufsignal'), icon: 'eye', run: () => setWhale(w.adresse, 'folgen_hand', lauf, after) },
        { label: t('trading.nurBeobachten'), icon: 'user', run: () => setWhale(w.adresse, 'beobachten', lauf, after) },
        { label: t('trading.sperren'), icon: 'lock', kind: 'danger', run: () => setWhale(w.adresse, 'gesperrt_hand', lauf, after) }] }));
    }
    return li;
  }));
  return compact ? h('div', {}, list, h('a', { class: 'btn small ghost', href: '#/trading/wale' }, icon('eye', 14), t('trading.alleWallets'))) : list;
}

async function setWhale(adresse, status, lauf, after) {
  try {
    const res = await withVault(() => put(`/trading/wale/${encodeURIComponent(adresse)}`, { status, lauf }));
    if (res) { toast(status === 'folgen_hand' ? t('trading.gefolgtKaeufeDieserWallet') : status === 'gesperrt_hand' ? t('trading.gesperrt') : t('trading.wirdNurBeobachtet')); after(); }
  } catch (error) { toast(error.message, 'error'); }
}

function positionsList(rows, cfg, refresh) {
  if (!rows.length) return h('p', { class: 'muted' }, t('trading.nochKeinePositionen'));
  return h('ul', { class: 'tr-positions' }, rows.map((p) => {
    const change = p.einstieg ? (p.letzter / p.einstieg - 1) * 100 : 0;
    const closed = p.status === 'geschlossen';
    const li = h('li', { class: `tr-pos ${p.status}` },
      h('div', { class: 'tr-pos-top' },
        h('strong', {}, p.symbol), h('span', { class: 'muted small' }, p.name),
        closed ? h('span', { class: `tr-pnl ${p.pnl_usd >= 0 ? 'up' : 'down'}` }, signed(p.pnl_usd))
          : h('span', { class: `tr-pnl ${change >= 0 ? 'up' : 'down'}` }, `${change >= 0 ? '+' : ''}${change.toFixed(1).replace('.', ',')} %`),
        h('span', { class: `sk-pill ${closed ? 'mid' : p.status === 'festgesteckt' ? 'bad' : 'ok'}` }, h('i'), closed ? t('trading.closedWord') : p.status === 'festgesteckt' ? t('trading.stuck') : t('trading.openWord'))),
      closed ? null : positionBar(p, cfg),
      h('p', { class: 'muted small' }, t('trading.sicherheit', { time: time(p.geoeffnet), usd: usd(p.einsatz_usd), sicherheit: p.sicherheit, v4: p.signal ? ` · ${p.signal}` : '', v5: p.grund ? ` · ${p.grund}` : '' })),
      p.ki ? h('p', { class: 'small tr-ki' }, icon('cpu', 12), p.ki) : null);
    if (!closed) {
      onLongPress(li, () => actionSheet({ title: p.symbol, actions: [{ label: t('trading.jetztVerkaufen'), icon: 'check', run: async () => {
        try { const res = await post(`/trading/positionen/${p.id}/verkaufen`); toast(t('trading.verkauftErloest', { usd: usd(res.erloes_usd) })); refresh(); } catch (error) { toast(error.message, 'error'); }
      } }] }));
    }
    return li;
  }));
}

function candidatesList(rows) {
  if (!rows.length) return h('p', { class: 'muted' }, t('trading.nochKeineKandidatenDer'));
  return h('ul', { class: 'tr-cands' }, rows.map((c) => h('li', {},
    h('span', { class: `tr-ampel ${AMPEL[c.ampel] || 'mid'}`, title: t('trading.ampel', { ampel: c.ampel }) }),
    h('div', { class: 'tr-cand-main' },
      h('div', {}, h('strong', {}, c.symbol), h('span', { class: 'muted small' }, ` ${c.name}`), c.signal ? h('span', { class: 'sk-chip tr-sig' }, icon('bell', 11), c.signal) : null),
      h('p', { class: 'muted small' }, c.begruendung || (c.gruende || []).slice(0, 2).join(' · '))),
    h('div', { class: 'tr-cand-side' }, h('strong', {}, String(c.sicherheit)), h('small', { class: `tr-dec ${c.entscheidung}` }, DECISION[c.entscheidung] || c.entscheidung)))));
}

// --- Einstellungen ---------------------------------------------------------------------------------------------------
function numField(cfg, path, label, { unit = '', help = '', step = 'any', min = 0 } = {}) {
  const [a, b] = path.split('.');
  const value = b ? cfg[a][b] : cfg[a];
  const input = h('input', { type: 'number', step, min, value, inputmode: 'decimal', name: path });
  return { path, input, el: field(label, h('div', { class: 'sk-euro' }, input, unit ? h('span', {}, unit) : null), help) };
}

function toggleField(cfg, path, label, hint = '') {
  const [a, b] = path.split('.');
  const input = h('input', { type: 'checkbox', checked: !!(b ? cfg[a][b] : cfg[a]), name: path });
  return { path, input, bool: true, el: h('label', { class: 'sk-toggle' }, h('span', { class: 'sk-toggle-text' }, h('strong', {}, label), hint ? h('small', {}, hint) : null), h('span', { class: 'switch' }, input, h('i'))) };
}

async function renderSettings(main) {
  const data = await get('/trading');
  const cfg = data.einstellungen;
  const page = h('div', { class: 'page tr-page' });
  const fields = [];
  const add = (f) => { fields.push(f); return f.el; };
  const quelle = h('div', { class: 'segmented', role: 'radiogroup' }, [['uebung', t('trading.uebungsmarktSimuliert')], ['live', t('trading.echterMarkt')]].map(([v, l]) =>
    h('button', { type: 'button', class: cfg.quelle === v ? 'active' : '', 'aria-pressed': String(cfg.quelle === v), onClick: (e) => { quelle.dataset.value = v; quelle.querySelectorAll('button').forEach((b) => b.classList.toggle('active', b === e.currentTarget)); } }, l)));
  quelle.dataset.value = cfg.quelle;
  const wallet = h('select', { name: 'wallet_id' }, h('option', { value: '' }, t('trading.keineNurPapierhandel')),
    data.wallets.map((w) => h('option', { value: w.id, selected: w.id === cfg.wallet_id, disabled: !!w.locked }, `${w.name} · ${w.kind_label}${w.network_name ? ` · ${w.network_name}` : ''}${w.locked ? ' (gesperrt)' : ''}`)));
  const groups = {};
  data.modelle.forEach((m) => { (groups[m.group || t('trading.modelle')] ||= []).push(m); });
  const model = h('select', { name: 'modell' }, h('option', { value: '' }, t('trading.keinsNurNachRegeln')),
    Object.entries(groups).map(([g, ms]) => h('optgroup', { label: g }, ms.map((m) => h('option', { value: m.id, selected: m.id === cfg.modell }, m.label)))),
    cfg.modell && !data.modelle.some((m) => m.id === cfg.modell) ? h('option', { value: cfg.modell, selected: true }, cfg.modell) : null);
  const accounts = h('textarea', { rows: 2, name: 'x_konten', placeholder: 'elonmusk, realDonaldTrump' }, cfg.signale.x_konten.join(', '));
  const words = h('input', { type: 'text', name: 'stichwoerter', value: cfg.signale.stichwoerter.join(', '), placeholder: t('trading.zBMarsDoge') });
  const notify = h('select', { name: 'mitteilungen' }, [['alle', t('trading.allesJederKaufUnd')], ['wichtig', t('trading.wichtigesEchteTradesGrenzen')], ['aus', t('trading.keine')]].map(([v, l]) => h('option', { value: v, selected: cfg.mitteilungen === v }, l)));
  const values = () => {
    const out = { filter: {}, signale: {}, strategie: {} };
    for (const f of fields) {
      const [a, b] = f.path.split('.');
      const v = f.bool ? f.input.checked : Number(f.input.value);
      if (b) out[a][b] = v; else out[a] = v;
    }
    out.quelle = quelle.dataset.value; out.wallet_id = wallet.value; out.modell = model.value; out.mitteilungen = notify.value;
    out.signale.x_konten = accounts.value; out.signale.stichwoerter = words.value;
    return out;
  };
  const save = async () => {
    try {
      const res = await withVault(() => put('/trading/einstellungen', { werte: values() }));
      if (res) { toast(t('trading.gespeichert')); renderSettings(main); }
    } catch (error) { toast(error.message, 'error'); }
  };
  const echt = cfg.handel === 'echt';
  const recommendation = data.empfehlung;
  clear(page,
    h('a', { class: 'back', href: '#/trading' }, icon('chevron', 14), t('trading.trading')),
    h('div', { class: 'page-head' }, h('div', {}, h('h1', {}, t('trading.grenzenEinstellungen')), h('p', { class: 'muted' }, t('trading.senkenGehtSofortLockern')))),
    tabs('einstellungen'),
    data.abweichungen?.length ? recoBanner(data, () => renderSettings(main)) : null,
    h('div', { class: 'tr-settings' },
      h('section', { class: 'panel glass tr-form' }, h('h2', {}, icon('landmark', 18), t('trading.geld')),
        h('div', { class: 'sk-limit-grid' },
          add(numField(cfg, 'budget_usd', t('trading.geldgrenzeInsgesamtImMarkt'), { unit: '$', help: t('trading.mehrStecktDerSniper') })),
          add(numField(cfg, 'einsatz_usd', t('trading.einsatzJeTrade'), { unit: '$', help: t('trading.dieKIDarfWeniger') })),
          add(numField(cfg, 'tagesverlust_usd', t('trading.tagesverlustHoechstens'), { unit: '$', help: t('trading.erreichtBisMitternachtKein') })),
          add(numField(cfg, 'max_offen', t('trading.offenePositionenHoechstens'), { step: '1', min: 1 })),
          add(numField(cfg, 'max_trades_stunde', t('trading.kaeufeJeStundeHoechstens'), { step: '1', min: 1 })),
          add(numField(cfg, 'verlust_serie', t('trading.pauseNachVerlustenIn'), { step: '1', help: t('trading.0KeinePause') })),
          add(numField(cfg, 'pause_min', t('trading.pauseDauert'), { unit: 'min', step: '1' })),
          add(numField(cfg, 'papier_start_usd', t('trading.startguthabenImPapierhandel'), { unit: '$' })))),
      h('section', { class: 'panel glass tr-form' }, h('h2', {}, icon('trend', 18), t('trading.ausstieg')),
        h('div', { class: 'sk-limit-grid' },
          add(numField(cfg, 'stop_loss_pct', t('trading.stopLoss'), { unit: '%', help: t('trading.verkaufBeiDiesemVerlust') })),
          add(numField(cfg, 'take_profit_pct', t('trading.takeProfit'), { unit: '%' })),
          add(numField(cfg, 'tp_anteil_pct', t('trading.beimTakeProfitVerkaufen'), { unit: '%', help: t('trading.restLaeuftMitNachlauf') })),
          add(numField(cfg, 'trailing_pct', t('trading.nachlaufStopp'), { unit: '%', help: t('trading.soWeitUnterDem') })),
          add(numField(cfg, 'trailing_ab_pct', t('trading.nachlaufStoppAb'), { unit: '%', help: t('trading.sobaldDiePositionSo') })),
          add(numField(cfg, 'max_haltezeit_min', t('trading.haltezeitHoechstens'), { unit: 'min', step: '1' })),
          add(numField(cfg, 'zeit_stopp_s', t('trading.zeitStoppNach'), { unit: 's', step: '1', help: t('trading.schwungVerpufftNachSo') })),
          add(numField(cfg, 'zeit_stopp_min_pct', t('trading.nichtMindestensImPlus'), { unit: '%' })),
          add(numField(cfg, 'migration_verkauf_pct', t('trading.beiGraduierungVerkaufen'), { unit: '%', help: t('trading.wechselZuPumpSwap70') })),
          add(numField(cfg, 'slippage_pct', t('trading.schlupfHoechstens'), { unit: '%', help: t('trading.mehrLaedtSandwichBots') })))),
      h('section', { class: 'panel glass tr-form' }, h('h2', {}, icon('bolt', 18), t('trading.einstieg')),
        h('p', { class: 'muted small' }, t('trading.dreiEinstiegsartenDieWerte')),
        add(toggleField(cfg, 'strategie.snipe', t('trading.sniperInDenErsten'), t('trading.nurOhneFremdeKaeufer'))),
        add(toggleField(cfg, 'strategie.snipe_nur_signal', t('trading.sniperNurZuEinem'), t('trading.ohneSignalIstSniping'))),
        h('div', { class: 'sk-limit-grid' },
          add(numField(cfg, 'strategie.snipe_max_bundle', t('trading.sniperKaeuferImErstellungsblock'), { step: '1' })),
          add(numField(cfg, 'strategie.snipe_max_dev_pct', t('trading.sniperEntwicklerHaeltHoechstens'), { unit: '%' }))),
        add(toggleField(cfg, 'strategie.momentum', t('trading.schwungEchteNachfrageAuf'), t('trading.kurveSteigtSchnellViele'))),
        h('div', { class: 'sk-limit-grid' },
          add(numField(cfg, 'strategie.min_kurve_pct', t('trading.kurveAb'), { unit: '%', help: t('trading.309000Marktwert') })),
          add(numField(cfg, 'strategie.max_kurve_pct', t('trading.kurveBis'), { unit: '%' })),
          add(numField(cfg, 'strategie.min_tempo_30s', t('trading.tempoKurveIn30'), { unit: t('trading.pkt') })),
          add(numField(cfg, 'strategie.min_kaeufer_1m', t('trading.neueKaeuferJeMinute'), { step: '1' })),
          add(numField(cfg, 'strategie.max_verkauf_pct', t('trading.anteilVerkaeufeHoechstens'), { unit: '%' })),
          add(numField(cfg, 'strategie.max_alter_s', t('trading.coinHoechstensSoAlt'), { unit: 's', step: '1' }))),
        add(toggleField(cfg, 'strategie.copy', t('trading.walSignalMitkaufenWenn'), t('trading.nurWalletsMitBeleg'))),
        h('div', { class: 'sk-limit-grid' },
          add(numField(cfg, 'strategie.copy_max_verzoegerung_s', t('trading.walHoechstensSoSpaet'), { unit: 's', help: t('trading.nach2MinutenVerliert') })),
          add(numField(cfg, 'strategie.copy_max_anstieg_pct', t('trading.walKursSeitdemHoechstens'), { unit: '%' })),
          add(numField(cfg, 'strategie.copy_min_trades', t('trading.walTradesMindestens'), { step: '1' })),
          add(numField(cfg, 'strategie.copy_min_t', t('trading.walBelegTWert2'), { step: '0.1', help: t('trading.164595Sicher') }))),
        add(toggleField(cfg, 'strategie.wale_inspizieren', t('trading.nachJedemVerkaufDie'), t('trading.erstNachDemVerkauf'))),
        add(toggleField(cfg, 'strategie.wale_auto_folgen', t('trading.guteWalletsSelbstAuf')))),
      h('section', { class: 'panel glass tr-form' }, h('h2', {}, icon('network', 18), t('trading.kettenScan')),
        h('p', { class: 'muted small' }, t('trading.vorJedemKaufDie')),
        add(toggleField(cfg, 'filter.kette_scan', t('trading.kettenScanVorJedem'), t('trading.ohneErgebnisKeinKauf'))),
        h('div', { class: 'sk-limit-grid' },
          add(numField(cfg, 'filter.max_cluster_pct', t('trading.groessterWalletVerbundHoechstens'), { unit: '%' })),
          add(numField(cfg, 'filter.max_verbunden_pct', t('trading.alleVerbundenenWalletsHoechstens'), { unit: '%' })),
          add(numField(cfg, 'filter.max_wash', t('trading.ueberweisungenZwischenHalternHoechstens'), { step: '1' })),
          add(numField(cfg, 'filter.max_bundle_wallets', t('trading.fremdeKaeuferImErstellungsblock'), { step: '1', help: t('trading.51930Rug') })),
          add(numField(cfg, 'filter.max_frisch_pct', t('trading.anteilFrischerWalletsUnter'), { unit: '%' }))),
        add(toggleField(cfg, 'filter.notfall_verkauf', t('trading.verkauftEntwicklerOderVerbund')))),
      h('section', { class: 'panel glass tr-form' }, h('h2', {}, icon('clock', 18), t('trading.tempo')),
        h('p', { class: 'muted small' }, t('trading.soSchnellKauftDer', { replace: String(data.tempo_ohne_ki.kauf_s).replace('.', ','), mensch_s: data.tempo.mensch_s, v3: data.strom.an ? (data.strom.verbunden ? t('trading.connected') : t('trading.anNichtVerbunden')) : t('trading.off') })),
        h('div', { class: 'sk-limit-grid' },
          add(numField(cfg, 'prioritaet_sol', t('trading.prioritaetsgebuehr'), { unit: 'SOL', step: '0.0001', help: t('trading.000082Block') })),
          add(numField(cfg, 'jito_tip_sol', t('trading.jitoTrinkgeld'), { unit: 'SOL', step: '0.0001', help: t('trading.zaehltMitZurGebuehr') })),
          add(numField(cfg, 'ki_latenz_s', t('trading.denkzeitDerKIFuer'), { unit: 's', step: '0.1' }))),
        add(toggleField(cfg, 'ki_beim_sniper', t('trading.kiAuchBeimSniper'), t('trading.ausSchnellerDortEntscheiden')))),
      h('section', { class: 'panel glass tr-form' }, h('h2', {}, icon('shield', 18), t('trading.scamPruefung')),
        h('p', { class: 'muted small' }, t('trading.wieTrojanBullXGMGN')),
        h('div', { class: 'sk-limit-grid' },
          add(numField(cfg, 'filter.min_sicherheit', t('trading.sicherheitswertMindestens'), { step: '1', help: '0–100' })),
          add(numField(cfg, 'filter.min_liquiditaet_usd', t('trading.liquiditaetMindestens'), { unit: '$', step: '100' })),
          add(numField(cfg, 'filter.min_volumen_5m_usd', t('trading.volumen5MinMindestens'), { unit: '$', step: '100' })),
          add(numField(cfg, 'filter.min_holder', t('trading.halterMindestens'), { step: '1' })),
          add(numField(cfg, 'filter.max_top10_pct', t('trading.top10HalterHoechstens'), { unit: '%' })),
          add(numField(cfg, 'filter.max_dev_pct', t('trading.entwicklerHaeltHoechstens'), { unit: '%' })),
          add(numField(cfg, 'filter.max_bundle_pct', t('trading.gebuendelteKaeufeHoechstens'), { unit: '%' })),
          add(numField(cfg, 'filter.min_lp_gesperrt_pct', t('trading.liquiditaetGesperrtMindestens'), { unit: '%' })),
          add(numField(cfg, 'filter.min_alter_s', t('trading.alterMindestens'), { unit: 's', step: '1', help: t('trading.dieErstenBotsVerkaufen') })),
          add(numField(cfg, 'filter.max_alter_min', t('trading.alterHoechstens'), { unit: 'min', step: '1' })),
          add(numField(cfg, 'filter.max_steuer_pct', t('trading.transfergebuehrHoechstens'), { unit: '%' }))),
        add(toggleField(cfg, 'filter.mint_authority_weg', t('trading.mintAuthorityMussAbgegeben'), t('trading.sonstKannDerErsteller'))),
        add(toggleField(cfg, 'filter.freeze_authority_weg', t('trading.freezeAuthorityMussWeg'), t('trading.sonstKannDerErsteller2'))),
        add(toggleField(cfg, 'filter.verkauf_test', t('trading.verkaufVorherTestenHoneypot'), t('trading.jupiterAngebotZurueckIn'))),
        add(toggleField(cfg, 'filter.socials_noetig', t('trading.webseiteSocialsPflicht')))),
      h('section', { class: 'panel glass tr-form' }, h('h2', {}, icon('bell', 18), t('trading.signale')),
        h('p', { class: 'muted small' }, t('trading.postsDieserXKonten')),
        field(t('trading.beobachteteXKonten'), accounts, t('trading.mitKommaGetrenntOhne')),
        field(t('trading.eigeneStichwoerter'), words, t('trading.zusaetzlichZuDenWoertern')),
        h('div', { class: 'sk-limit-grid' }, add(numField(cfg, 'signale.fenster_min', t('trading.startZaehltBisNach'), { unit: 'min', step: '1', min: 1 }))),
        add(toggleField(cfg, 'signale.nur_mit_signal', t('trading.nurCoinsZuEinem'), t('trading.imUebungsmarktMeistBesser')))),
      h('section', { class: 'panel glass tr-form' }, h('h2', {}, icon('cpu', 18), t('trading.kiModell')),
        field(t('trading.modellAPIOderLokal'), model, t('trading.dieKIPrueftJeden')),
        add(toggleField(cfg, 'ki_an', t('trading.kiPrueftVorJedem'))),
        h('div', { class: 'sk-limit-grid' }, add(numField(cfg, 'ki_timeout_s', t('trading.antwortetSieNichtIn'), { unit: 's', step: '1', min: 1, help: t('trading.wirdNichtGekauft') }))),
        h('div', { class: 'tr-reco' }, h('h3', {}, icon('spark', 15), t('trading.meineEmpfehlung')), h('p', {}, recommendation.kurz),
          h('ul', {}, recommendation.punkte.map((p) => h('li', {}, h('strong', {}, p.titel), h('span', { class: 'muted small' }, p.text),
            p.modell ? h('button', { type: 'button', class: 'btn small ghost', onClick: () => {
              if (![...model.options].some((o) => o.value === p.modell)) model.append(h('option', { value: p.modell }, p.modell));
              model.value = p.modell; toast(t('trading.uebernommenSpeichernNichtVergessen'));
            } }, t('trading.uebernehmen')) : null))),
          h('p', { class: 'muted small' }, recommendation.hinweis),
          h('a', { class: 'btn small', href: '#/feintuning' }, icon('layers', 14), t('trading.tradingDatensatzImLabor')))),
      h('section', { class: 'panel glass tr-form' }, h('h2', {}, icon('globe', 18), t('trading.marktWallet')),
        field(t('trading.woherKommenDieCoins'), quelle, t('trading.uebungsmarktErfundenOhneNetz')),
        field(t('trading.walletFuerEchtenHandel'), wallet, t('trading.solanaWalletFrischeCoins')),
        h('a', { class: 'btn small ghost', href: '#/skills/geld' }, icon('plus', 14), t('trading.walletAnlegen')),
        field(t('trading.mitteilungenAuchTelegram'), notify)),
      h('section', { class: `panel glass tr-form tr-echt ${echt ? 'on' : ''}` }, h('h2', {}, icon('lock', 18), t('trading.echterHandel')),
        echt ? h('p', {}, h('strong', {}, t('trading.freigeschaltet')), t('trading.jedeZahlungPrueftZusaetzlich'))
          : h('p', {}, t('trading.ausGisHandeltNur')),
        echt ? h('button', { class: 'btn', type: 'button', onClick: async () => { await del('/trading/echt'); toast(t('trading.zurueckImPapierhandel')); renderSettings(main); } }, icon('shield', 16), t('trading.zurueckZumPapierhandel'))
          : h('button', { class: 'btn danger', type: 'button', onClick: () => unlockReal(main, data) }, icon('key', 16), t('trading.echtenHandelFreischalten')))),
    h('div', { class: 'tr-savebar' }, h('button', { class: 'btn primary', type: 'button', onClick: save }, icon('check', 16), t('common.save'))));
  clear(main, page);
}

async function unlockReal(main, data) {
  if (!data.tresor_offen && !await unlockVault(t('trading.echtenHandelFreischaltenGeht'))) return;
  const pw = h('input', { type: 'password', autocomplete: 'current-password', name: 'echt-passwort' });
  const word = h('input', { type: 'text', name: 'echt-wort', placeholder: 'ECHT', autocapitalize: 'characters' });
  modal({ title: t('trading.echtenHandelFreischalten'), body: h('div', { class: 'form' },
    h('p', { class: 'note bad' }, icon('alert', 14), t('trading.memeCoinsSindExtrem')),
    h('p', { class: 'muted' }, t('trading.einsatzJeTradeGeldgrenze2', { usd: usd(data.einstellungen.einsatz_usd), usd2: usd(data.einstellungen.budget_usd), usd3: usd(data.einstellungen.tagesverlust_usd) })),
    field(t('trading.anmeldepasswort'), pw), field(t('trading.zurBestaetigungECHTEintippen'), word)),
  actions: [{ label: t('common.cancel') }, { label: t('trading.freischalten'), kind: 'danger', run: async () => {
    try { await post('/trading/echt', { password: pw.value, bestaetigung: word.value }); toast(t('trading.echterHandelFreigeschaltetStarten')); renderSettings(main); return true; } catch (error) {
      if (error instanceof ApiError && error.status === 423 && await unlockVault(error.message)) return false;
      toast(error.message, 'error'); return false;
    }
  } }] });
}

// --- Probeläufe ------------------------------------------------------------------------------------------------------
async function renderProbe(main) {
  const data = await get('/trading');
  const page = h('div', { class: 'page tr-page' });
  const hours = h('select', { name: 'stunden' }, [[6, t('trading.6Stunden')], [24, t('trading.24Stunden')], [72, t('trading.3Tage')], [168, t('trading.7Tage')]].map(([v, l]) => h('option', { value: v, selected: v === 24 }, l)));
  const seed = h('input', { type: 'text', inputmode: 'numeric', pattern: '[0-9]*', name: 'seed', value: '7' });
  const name = h('input', { type: 'text', name: 'name', placeholder: t('trading.zBNurMit') });
  const withAi = h('input', { type: 'checkbox', name: 'mit_ki' });
  const runs = data.laeufe.filter((r) => r.art === 'probe');
  const go = async (btn) => {
    btn.disabled = true; btn.textContent = t('trading.laeuft');
    try {
      const res = await post('/trading/probelauf', { stunden: Number(hours.value), seed: Number(seed.value), mit_ki: withAi.checked, name: name.value });
      toast(t('trading.probelaufFertigInS', { signed: signed(res.ergebnis_usd), dauer_s: res.dauer_s }));
      navigate(`#/trading?lauf=${res.lauf}`);
    } catch (error) { toast(error.message, 'error'); btn.disabled = false; btn.textContent = t('trading.probelaufStarten'); }
  };
  const startBtn = h('button', { class: 'btn primary', type: 'button', onClick: (e) => go(e.currentTarget) }, icon('play', 16), t('trading.probelaufStarten'));
  clear(page,
    h('a', { class: 'back', href: '#/trading' }, icon('chevron', 14), t('trading.trading')),
    h('div', { class: 'page-head' }, h('div', {}, h('h1', {}, t('trading.probelaeufe')), h('p', { class: 'muted' }, t('trading.stundenImUebungsmarktIn')))),
    tabs('probelauf'),
    h('div', { class: 'tr-settings' },
      h('section', { class: 'panel glass tr-form' }, h('h2', {}, icon('flask', 18), t('trading.neuerProbelauf')),
        h('p', { class: 'muted small' }, t('trading.gleicherStartwertGleicherMarkt')),
        h('div', { class: 'sk-limit-grid' }, field(t('trading.dauer'), hours), field(t('trading.startwert'), seed, t('trading.andererWertAndererMarkt')), field(t('trading.name'), name)),
        h('label', { class: 'sk-toggle' }, h('span', { class: 'sk-toggle-text' }, h('strong', {}, t('trading.mitKIModell')), h('small', {}, t('trading.fragtDasGewaehlteModell'))), h('span', { class: 'switch' }, withAi, h('i'))),
        h('div', { class: 'sk-actions' }, startBtn),
        h('p', { class: 'muted small' }, icon('info', 12), t('trading.derUebungsmarktBildetPump'))),
      searchPanel(data, main),
      h('section', { class: 'panel glass tr-form' }, h('h2', {}, icon('chart', 18), t('trading.ergebnisseImVergleich')),
        runs.length ? hbars(runs.slice(0, 12).map((r) => ({ label: r.name, value: Math.abs(r.ergebnis?.ergebnis_usd || 0), color: (r.ergebnis?.ergebnis_usd || 0) >= 0 ? 'var(--ok)' : 'var(--danger)' })),
          { format: (v) => usd(v) }) : h('p', { class: 'muted' }, t('trading.nochKeineProbelaeufe')),
        runs.length ? legend([{ label: t('trading.gewinn'), color: 'var(--ok)' }, { label: t('trading.verlust'), color: 'var(--danger)' }]) : null,
        h('ul', { class: 'tr-runs' }, runs.map((r) => {
          const e = r.ergebnis || {};
          const li = h('li', {}, h('a', { href: `#/trading?lauf=${r.id}` },
            h('div', {}, h('strong', {}, r.name), h('small', { class: 'muted' }, ` · ${relTime(r.ts)}`)),
            h('div', { class: 'tr-run-stats' }, h('span', {}, t('trading.trades2', { v1: e.trades ?? 0 })), h('span', {}, t('trading.treffer', { pct: pct(e.trefferquote) })),
              h('span', {}, t('trading.rueckgang', { pct: pct(e.max_drawdown_pct, 1) })), h('strong', { class: (e.ergebnis_usd || 0) >= 0 ? 'up' : 'down' }, signed(e.ergebnis_usd || 0)))));
          onLongPress(li, () => actionSheet({ title: r.name, actions: [{ label: t('common.delete'), icon: 'trash', kind: 'danger', run: async () => { await del(`/trading/laeufe/${r.id}`); toast(t('trading.geloescht')); renderProbe(main); } }] }));
          return li;
        })))));
  clear(main, page);
}

function searchPanel(data, main) {
  const box = h('section', { class: 'panel glass tr-form' });
  const versuche = h('select', { name: 'versuche' }, [[20, t('trading.20Kombinationen3Min')], [40, t('trading.40Kombinationen5Min')], [100, t('trading.100Kombinationen12Min')]].map(([v, l]) => h('option', { value: v, selected: v === 40 }, l)));
  let poll = null;
  const draw = (state) => {
    const res = state.ergebnis;
    const known = data.suche;
    clear(box, h('h2', {}, icon('target', 18), t('trading.parameterSuche')),
      h('p', { class: 'muted small' }, t('trading.spieltVieleKombinationenDer')),
      h('div', { class: 'tr-search-steps' },
        kpi(t('trading.vorher7Maerkte'), signed(known.vorher.summe_usd), t('trading.tradesTreffer', { trades: known.vorher.trades, pct: pct(known.vorher.trefferquote) }), 'down'),
        kpi(t('trading.empfohlen7Maerkte'), signed(known.nachher.summe_usd), t('trading.tradesTreffer', { trades: known.nachher.trades, pct: pct(known.nachher.trefferquote) }), 'up'),
        kpi(t('trading.groessterRueckgang'), pct(known.nachher.max_drawdown_pct, 1), t('trading.before', { value: pct(known.vorher.max_drawdown_pct, 1) }))),
      h('p', { class: 'muted small' }, known.hinweis),
      state.laeuft ? h('div', {},
        h('div', { class: 'tr-progress' }, h('i', { style: { width: `${Math.round((state.fertig / Math.max(state.gesamt, 1)) * 100)}%` } })),
        h('p', { class: 'small' }, t('trading.vonS', { v1: state.phase === 'test' ? t('trading.pruefungAufFrischenMaerkten') : t('trading.training'), fertig: state.fertig, gesamt: state.gesamt, sekunden: state.sekunden, v5: state.bester != null ? t('trading.besteBewertung', { replace: String(state.bester).replace('.', ',') }) : '' })))
        : h('div', { class: 'tr-search-run' }, versuche, h('button', { class: 'btn primary', type: 'button', onClick: async () => {
          try { draw(await post('/trading/optimieren', { versuche: Number(versuche.value) })); watch(); } catch (error) { toast(error.message, 'error'); }
        } }, icon('play', 16), t('trading.sucheStarten'))),
      state.fehler ? h('p', { class: 'note bad' }, icon('alert', 14), state.fehler) : null,
      res && !state.laeuft ? h('div', {},
        h('h3', {}, t('trading.letztesErgebnis', { v1: res.fertig_ts ? ` · ${relTime(res.fertig_ts)}` : '' })),
        h('p', { class: 'small' }, t('trading.aufFrischenMaerktenMedian', { v1: res.test_maerkte?.length || 4, signed: signed(res.test.median_usd), trades: res.test.trades, pct: pct(res.test.trefferquote), pct5: pct(res.test.schnitt_pct, 1), v6: res.aktuell ? t('trading.deineWerteMedian', { signed: signed(res.aktuell.median_usd) }) : '' })),
        Object.keys(res.aenderungen || {}).length ? h('ul', { class: 'tr-changes' }, Object.entries(res.aenderungen).map(([key, c]) => h('li', {},
          h('span', {}, KEY_LABEL[key] || key), h('span', { class: 'tr-change-val' }, `${fmtVal(c.alt)} → `, h('b', {}, fmtVal(c.neu)))))) : h('p', { class: 'muted' }, t('trading.deineWerteWarenSchon')),
        Object.keys(res.aenderungen || {}).length ? h('div', { class: 'sk-actions' }, h('button', { class: 'btn', type: 'button', onClick: async () => {
          try { const r = await withVault(() => post('/trading/optimieren/uebernehmen')); if (r) toast(r.gelockert?.length ? t('trading.uebernommenMitPasswortWeil') : t('trading.uebernommen')); } catch (error) { toast(error.message, 'error'); }
        } }, icon('check', 16), t('trading.dieseWerteUebernehmen'))) : null) : null);
  };
  const watch = () => {
    clearInterval(poll);
    poll = setInterval(async () => {
      if (!box.isConnected) { clearInterval(poll); return; }
      const state = await get('/trading/optimieren').catch(() => null);
      if (!state) return;
      whenDropdownsClosed(() => draw(state));
      if (!state.laeuft) clearInterval(poll);
    }, 2000);
  };
  draw(data.optimierung || { laeuft: false });
  if (data.optimierung?.laeuft) watch();
  return box;
}

// --- Wal-Radar -------------------------------------------------------------------------------------------------------
async function renderWhales(main) {
  const data = await get('/trading');
  const lauf = data.status.lauf;
  const page = h('div', { class: 'page tr-page' });
  const addr = h('input', { type: 'text', name: 'wal-adresse', placeholder: t('trading.walletAdresseSolana'), autocomplete: 'off', spellcheck: 'false' });
  const reload = () => renderWhales(main);
  const rows = data.wale || [];
  const counts = { folgen: rows.filter((w) => w.status.startsWith('folgen')).length, beobachten: rows.filter((w) => w.status === 'beobachten').length, gesperrt: rows.filter((w) => w.status.startsWith('gesperrt')).length };
  clear(page,
    h('a', { class: 'back', href: '#/trading' }, icon('chevron', 14), t('trading.trading')),
    h('div', { class: 'page-head' }, h('div', {}, h('h1', {}, t('trading.walRadar')), h('p', { class: 'muted' }, t('trading.walletsDieFruehIn')))),
    tabs('wale'),
    h('div', { class: 'tr-kpis' }, kpi(t('trading.gefolgt'), String(counts.folgen), t('trading.kaeufeKaufsignal')), kpi(t('trading.beobachtet'), String(counts.beobachten), t('trading.nochZuWenigBeleg')), kpi(t('trading.gesperrt2'), String(counts.gesperrt), t('trading.lockvoegelUndVerlierer'))),
    h('div', { class: 'tr-grid' },
      panel(t('trading.wallets'), whaleList(rows, reload, lauf), { wide: true, sub: t('trading.langeDrueckenFolgenBeobachten') }),
      panel(t('trading.soPrueftDerSniper'), h('div', { class: 'small' },
        h('p', {}, t('trading.nachJedemVerkaufNicht')),
        h('p', {}, t('trading.gefolgtWirdNurMit')),
        h('p', { class: 'muted' }, t('trading.rechercheKopieren2S'))), { wide: true }),
      panel(t('trading.walletVonHandHinzufuegen'), h('div', {},
        h('p', { class: 'muted small' }, t('trading.folgenHeisstMitkaufenDafuer')),
        h('div', { class: 'tr-whale-add' }, addr,
          h('button', { class: 'btn', type: 'button', onClick: () => addr.value.trim() && setWhale(addr.value.trim(), 'beobachten', lauf, reload) }, icon('user', 14), t('trading.beobachten')),
          h('button', { class: 'btn primary', type: 'button', onClick: () => addr.value.trim() && setWhale(addr.value.trim(), 'folgen_hand', lauf, reload) }, icon('eye', 14), t('trading.folgen')))), { wide: true })));
  clear(main, page);
}

export const TRADING_ICON = () => brandIcon('solana', 24);
