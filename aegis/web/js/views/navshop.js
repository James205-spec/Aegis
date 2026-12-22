// Shop für die linke Spalte (aegis/navigation.py): Das Zahnrad in der Seitenleiste macht den Mittelteil zu dieser
// Seite. Funktionen per Klick oder Drag & Drop in die Spalte holen, per × oder Zurückziehen herausnehmen.
// Die Auswahl gilt auf allen Geräten; neue Werkzeuge erscheinen hier mit „Neu“, die eigene Spalte bleibt unverändert.
// i18n: all texts from the catalog
import { del, post } from '../api.js';
import { endNavDrag, leaveNavShop, loadNav, navDrag, pinItem, pinnedItems, setPinned, state, unpinItem } from '../app.js';
import { clear, confirmDialog, h, icon, toast } from '../ui.js';
import { lazy, t } from '../i18n.js';

const CATEGORY_INTRO = lazy(() => ({
  Arbeiten: t('navshop.dasTaeglicheChatWissen'),
  'KI-Team': t('navshop.deineKIMitarbeiterUnd'),
  Recherche: t('navshop.pruefenRecherchierenBeobachten'),
  Kommunikation: t('navshop.whatsappUndEntwuerfe'),
  Labor: t('navshop.wasAufDeinerEigenen'),
  Persönlich: t('navshop.nurFuerDich'),
  Verwaltung: t('navshop.fuerAdministratoren'),
}));

export async function renderNavShop(main) {
  if (!state.nav || state.nav.fallback) await loadNav();
  const view = { query: '', category: '' };
  const page = h('div', { class: 'page wide navshop' });
  clear(main, page);
  const hadNew = (state.nav?.new_count || 0) > 0;

  const search = h('input', {
    type: 'search', class: 'navshop-search', placeholder: t('navshop.funktionenDurchsuchen'), 'aria-label': t('navshop.funktionenDurchsuchen'),
    onInput: (event) => { view.query = event.target.value; draw(); },
  });

  const card = (item) => {
    const el = h('article', {
      class: `navshop-card glass ${item.pinned ? 'is-pinned' : ''} ${item.new ? 'is-new' : ''}`,
      draggable: item.pinned ? null : 'true', dataset: { id: item.id, cat: item.category },
      title: item.pinned ? null : t('navshop.inDieLinkeSpalte'),
    },
    h('div', { class: 'navshop-top' },
      h('span', { class: 'navshop-ico' }, icon(item.icon, 22)),
      item.new ? h('span', { class: 'navshop-new' }, t('navshop.neu')) : null,
      item.pinned ? h('span', { class: 'navshop-in' }, icon('check', 13), t('navshop.inDerSpalte')) : h('span', { class: 'navshop-grip', 'aria-hidden': 'true' }, icon('grip', 16))),
    h('h3', {}, item.label),
    h('p', {}, item.description || ''),
    h('div', { class: 'navshop-foot' },
      item.pinned
        ? [h('a', { class: 'btn small ghost', href: item.href }, t('common.open')),
          h('button', { class: 'btn small', type: 'button', onClick: () => unpinItem(item.id) }, icon('x', 13), t('navshop.entfernen'))]
        : [h('button', { class: 'btn small primary', type: 'button', onClick: () => { pinItem(item.id); toast(t('navshop.stehtJetztInDer', { label: item.label })); } },
          icon('plus', 13), t('navshop.hinzufuegen')),
        h('a', { class: 'btn small ghost', href: item.href }, t('navshop.ansehen'))]));
    if (!item.pinned) {
      el.addEventListener('dragstart', (event) => {
        navDrag.id = item.id;
        navDrag.from = 'shop';
        event.dataTransfer.effectAllowed = 'copy';
        event.dataTransfer.setData('text/plain', item.label);
        document.body.classList.add('nav-dragging', 'nav-dragging-shop');
        requestAnimationFrame(() => el.classList.add('dragging'));
      });
      el.addEventListener('dragend', () => { el.classList.remove('dragging'); endNavDrag(); });
    }
    return el;
  };

  // „Deine Spalte“ – auf dem Handy (dort ist die Seitenleiste eingeklappt) mit Pfeilen statt Ziehen
  const mine = () => {
    const items = pinnedItems();
    const move = (index, delta) => {
      const ids = state.nav.pinned.slice();
      const visible = items.map((item) => item.id);
      const a = ids.indexOf(visible[index]);
      const b = ids.indexOf(visible[index + delta]);
      if (a < 0 || b < 0) return;
      [ids[a], ids[b]] = [ids[b], ids[a]];
      setPinned(ids);
    };
    return h('section', { class: 'navshop-mine glass' },
      h('h2', {}, t('navshop.deineSpalte')),
      items.length ? h('ol', {}, items.map((item, index) => h('li', {},
        icon(item.icon, 16), h('span', {}, item.label),
        h('button', { class: 'icon-btn', type: 'button', title: t('navshop.nachOben'), disabled: index === 0, onClick: () => move(index, -1) }, icon('up', 14)),
        h('button', { class: 'icon-btn', type: 'button', title: t('navshop.nachUnten'), disabled: index === items.length - 1, onClick: () => move(index, 1) }, icon('down', 14)),
        h('button', { class: 'icon-btn', type: 'button', title: t('navshop.entfernen'), onClick: () => unpinItem(item.id) }, icon('x', 14)))))
        : h('p', { class: 'muted small' }, t('navshop.nochLeerTippeUnten')));
  };

  const body = h('div', { class: 'navshop-body' });
  const draw = () => {
    const nav = state.nav;
    if (!nav) return;
    const needle = view.query.trim().toLowerCase();
    const items = nav.items.filter((item) => (!needle || `${item.label} ${item.description} ${item.category}`.toLowerCase().includes(needle))
      && (!view.category || (view.category === 'neu' ? item.new : view.category === 'frei' ? !item.pinned : item.category === view.category)));
    const pinnedCount = nav.items.filter((item) => item.pinned).length;
    const filters = [['', t('navshop.alle')], ...(nav.new_count ? [['neu', t('navshop.neu2', { new_count: nav.new_count })]] : []), ['frei', t('navshop.nichtInDerSpalte')],
      ...nav.categories.filter((cat) => nav.items.some((item) => item.category === cat)).map((cat) => [cat, cat])];
    const groups = nav.categories.map((cat) => [cat, items.filter((item) => item.category === cat)]).filter(([, list]) => list.length);
    clear(body,
      h('div', { class: 'navshop-tools' },
        h('div', { class: 'navshop-search-wrap' }, icon('search', 16), search),
        h('div', { class: 'segmented navshop-filter', role: 'tablist' }, filters.map(([id, label]) => h('button', {
          type: 'button', class: view.category === id ? 'active' : '', role: 'tab', 'aria-selected': String(view.category === id),
          onClick: () => { view.category = id; draw(); },
        }, label))),
        h('span', { class: 'navshop-count muted small' }, t('navshop.vonInDeinerSpalte', { pinnedCount, itemsCount: nav.items.length }))),
      mine(),
      groups.length ? groups.map(([cat, list]) => h('section', { class: 'navshop-group' },
        h('header', {}, h('h2', {}, cat), CATEGORY_INTRO[cat] ? h('p', { class: 'muted small' }, CATEGORY_INTRO[cat]) : null),
        h('div', { class: 'navshop-grid' }, list.map(card))))
        : h('div', { class: 'empty glass' }, icon('search', 26), h('p', {}, t('navshop.keinePassendeFunktionGefunden'))));
  };

  const dropZone = h('div', { class: 'navshop-dropzone', 'aria-hidden': 'true' }, icon('x', 18), t('navshop.hierLoslassenUmEs'));
  page.append(
    h('div', { class: 'page-head' },
      h('div', {},
        h('h1', {}, t('navshop.seitenleisteAnpassen')),
        h('p', { class: 'muted' }, t('navshop.ziehFunktionenInDie')
          + t('navshop.zumEntfernenAufKlicken')
          + t('navshop.bleibtSieWieSie'))),
      h('div', { class: 'page-actions' },
        h('button', {
          class: 'btn', type: 'button',
          onClick: async () => {
            if (!await confirmDialog(t('navshop.standardWiederherstellen'), t('navshop.dieLinkeSpalteSieht'))) return;
            try { state.nav = await del('/navigation'); } catch (error) { toast(error.message, 'error'); return; }
            window.dispatchEvent(new CustomEvent('aegis:nav'));
          },
        }, icon('refresh', 15), t('navshop.standard')),
        h('button', { class: 'btn primary', type: 'button', onClick: leaveNavShop }, icon('check', 15), t('common.done')))),
    dropZone, body);
  draw();

  // Aus der Spalte hierher ziehen = entfernen
  page.addEventListener('dragover', (event) => {
    if (navDrag.from !== 'side') return;
    event.preventDefault();
    event.dataTransfer.dropEffect = 'move';
    page.classList.add('drop-on');
  });
  page.addEventListener('dragleave', (event) => { if (!page.contains(event.relatedTarget)) page.classList.remove('drop-on'); });
  page.addEventListener('drop', (event) => {
    if (navDrag.from !== 'side') return;
    event.preventDefault();
    const id = navDrag.id;
    page.classList.remove('drop-on');
    endNavDrag();
    unpinItem(id);
  });

  const onChange = () => { if (page.isConnected) draw(); };
  window.addEventListener('aegis:nav-changed', onChange);
  return () => {
    window.removeEventListener('aegis:nav-changed', onChange);
    // Shop verlassen: Neues gilt als gesehen (der Punkt am Zahnrad verschwindet)
    if (hadNew || state.nav?.new_count) {
      post('/navigation/gesehen').then(() => window.dispatchEvent(new CustomEvent('aegis:nav')))
        .catch(() => { /* beim nächsten Mal */ });
    }
  };
}
