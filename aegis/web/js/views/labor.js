// Labor: alles für Tüftler – Lokale KI, Feintuning und KI-Rechner. Früher eigene Punkte in der Navigation,
// jetzt hier gebündelt (die Adressen #/lokal und #/feintuning bleiben).
// i18n: all texts from the catalog
import { get } from '../api.js';
import { state } from '../app.js';
import { clear, h, icon } from '../ui.js';
import { loadTeamCss } from './team-parts.js';
import { t } from '../i18n.js';

loadTeamCss();

export async function renderLabor(main) {
  const page = h('div', { class: 'page labor' });
  clear(main, page);
  const admin = state.user.role === 'admin';
  // Erst die Karten, dann der Rechnerstatus – die Seite wartet nie auf einen ausgeschalteten PC
  const foots = { lokal: h('div', { class: 'labor-foot' }, t('lab.oeffnen'), icon('chevron', 12)), rechner: h('div', { class: 'labor-foot' }, t('lab.oeffnen'), icon('chevron', 12)) };
  const cards = [
    {
      href: '#/lokal', icon: 'cpu', title: t('lab.lokaleKI'), foot: foots.lokal,
      text: t('lab.modelleAufDemEigenen'),
    },
    { href: '#/lokal/hardware', icon: 'cpu', title: t('lab.hardwareCheck'), text: t('lab.rechnerScannenWelcheLokalen') },
    { href: '#/lokal/ordner', icon: 'folder', title: t('lab.modellordner'), text: t('lab.dieModelleImExplorer') },
    { href: '#/lokal/passt', icon: 'table', title: t('lab.welchesModellPasst'), text: t('lab.dieMatrixFuerDeine') },
    state.features?.finetune ? { href: '#/feintuning', icon: 'layers', title: t('lab.feintuning'), text: t('lab.eigeneLokaleModelleTrainieren') } : null,
    {
      href: admin ? '#/einstellungen?tab=kirechner' : '#/lokal', icon: 'server', title: t('lab.kiRechner'), foot: foots.rechner,
      text: t('lab.weitereRechnerMacWindows'),
    },
  ].filter(Boolean);
  get('/team/rechner').then((compute) => {
    if (!page.isConnected || !compute) return;
    clear(foots.lokal, h('i', { class: `tm-dot ${compute.lokal ? 'ok' : 'off'}` }), compute.lokal ? t('lab.rechnerAn', { model: compute.model }) : (compute.model ? t('lab.rechnerGeradeAus') : t('lab.nochKeinModellGewaehlt')));
    if (compute.nodes?.length) clear(foots.rechner, icon('network', 14), t('lab.vonRechnernErreichbar', { filterCount: compute.nodes.filter((n) => n.online).length, nodesCount: compute.nodes.length }));
  }).catch(() => {});
  page.append(
    h('div', { class: 'page-head' }, h('div', {}, h('h1', {}, t('lab.labor')),
      h('p', { class: 'muted' }, t('lab.lokaleKIFeintuningUnd')))),
    h('div', { class: 'labor-grid' }, cards.map((card) => h('a', { class: 'labor-card glass', href: card.href },
      h('span', { class: 'labor-ico' }, icon(card.icon, 24)), h('h3', {}, card.title), h('p', {}, card.text),
      card.foot || h('div', { class: 'labor-foot' }, t('lab.oeffnen'), icon('chevron', 12))))));
}
