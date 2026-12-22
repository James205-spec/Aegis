// iPhone widget (Claude app): which Tailscale logins may read the AI brain and the running tasks, with a preview.
// Server side: aegis/iphone_widget.py, aegis/routers/widget.py.
// i18n: all texts from the catalog
import { del, get, post } from '../api.js';
import { onLongPress } from '../native.js';
import { actionSheet, clear, confirmDialog, h, icon, relTime, toast } from '../ui.js';
import { t, tNodes } from '../i18n.js';

function loadCss() {
  if (!document.getElementById('iphone-widget-css')) {
    document.head.append(h('link', { id: 'iphone-widget-css', rel: 'stylesheet', href: '/static/css/iphone-widget.css' }));
  }
}

function preview() {
  const stamp = Date.now();
  const shot = (size, label) => h('figure', { class: `iw-shot iw-${size}` },
    h('img', { src: `/api/widget/bild?groesse=${size}&s=2&t=${stamp}`, alt: t('iwidget.widget', { label }), loading: 'lazy' }),
    h('figcaption', { class: 'muted small' }, label));
  return h('section', { class: 'panel glass' },
    h('h3', {}, icon('spark', 18), t('iwidget.soSiehtEsGerade')),
    h('p', { class: 'muted' }, t('iwidget.laeuftNichtsZeigtDas')),
    h('div', { class: 'iw-shots' }, shot('small', t('iwidget.klein')), shot('medium', t('iwidget.mittel')), shot('large', t('iwidget.gross'))));
}

export async function renderIphoneWidget(main) {
  loadCss();
  const page = h('div', { class: 'page narrow iphone-widget' });
  clear(main, page);
  const listBox = h('div');
  const accessBox = h('div');
  const loginInput = h('input', { type: 'text', placeholder: t('iwidget.zBNameGmail'), 'aria-label': t('iwidget.tailscaleAnmeldung'), autocomplete: 'off' });

  const remove = async (item) => {
    if (!await confirmDialog(t('iwidget.freigabeEntfernen'), t('iwidget.dasWidgetAufGeraeten', { login: item.login }), t('iwidget.entfernen'))) return;
    try { const res = await del(`/widget/zugang/${item.id}`); toast(t('iwidget.freigabeEntfernt')); drawList(res.freigaben); } catch (error) { toast(error.message, 'error'); }
  };
  const allow = async (login) => {
    try {
      const res = await post('/widget/zugang', { login });
      toast(res.neu ? t('iwidget.istFreigegeben', { login: res.login }) : t('iwidget.warSchonFreigegeben', { login: res.login }), 'ok');
      loginInput.value = '';
      drawList(res.freigaben);
    } catch (error) { toast(error.message, 'error'); }
  };
  const drawList = (items) => {
    clear(listBox, items.length
      ? h('ul', { class: 'iw-list' }, items.map((item) => {
        const row = h('li', {},
          icon('phone', 18),
          h('div', { class: 'iw-who' }, h('strong', {}, item.login),
            h('small', { class: 'muted' }, item.last_used_at ? t('iwidget.lastFetched', { when: relTime(item.last_used_at) }) : t('iwidget.nochNichtAbgerufen'))),
          h('button', { class: 'icon-btn', type: 'button', title: t('iwidget.freigabeEntfernen2'), 'aria-label': t('iwidget.freigabeFuerEntfernen', { login: item.login }), onClick: () => remove(item) }, icon('trash', 14)));
        onLongPress(row, () => actionSheet({ title: item.login, actions: [{ label: t('iwidget.freigabeEntfernen2'), icon: 'trash', danger: true, run: () => remove(item) }] }));
        return row;
      }))
      : h('p', { class: 'muted small' }, t('iwidget.nochKeineFreigabeDas')));
  };

  const data = await get('/widget/zugang');
  clear(accessBox,
    data.login
      ? h('div', { class: 'iw-here' },
        h('p', {}, tNodes('iwidget.connectedAs', { login: h('strong', {}, data.login) })),
        h('button', { class: 'btn primary', type: 'button', onClick: () => allow(data.login) }, icon('check', 16), t('iwidget.dieseTailscaleAnmeldungFreigeben')))
      : h('p', { class: 'muted small' }, t('iwidget.oeffneDieseSeiteAm')),
    h('form', { class: 'inline-form', onSubmit: (event) => { event.preventDefault(); allow(loginInput.value); } },
      loginInput, h('button', { class: 'btn', type: 'submit' }, icon('plus', 14), t('iwidget.freigeben'))));
  drawList(data.freigaben);

  clear(page,
    h('a', { class: 'back', href: '#/profil' }, icon('chevron', 14), t('iwidget.profil')),
    h('header', { class: 'page-head' }, h('div', {}, h('h1', {}, 'iPhone-Widget'),
      h('p', { class: 'muted' }, t('iwidget.dasKIGehirnUnd')))),
    preview(),
    h('section', { class: 'panel glass' },
      h('h3', {}, icon('lock', 18), t('iwidget.freigabe')),
      h('p', { class: 'muted' }, t('iwidget.imWidgetStehtKein')),
      accessBox, listBox),
    h('section', { class: 'panel glass' },
      h('h3', {}, icon('phone', 18), t('iwidget.einrichten')),
      h('ol', { class: 'install-steps' },
        h('li', {}, h('span', { class: 'step-icon' }, icon('lock', 18)), h('span', {}, t('iwidget.obenDeineTailscaleAnmeldung'))),
        h('li', {}, h('span', { class: 'step-icon' }, icon('phone', 18)), h('span', {}, t('iwidget.inDerClaudeApp'))),
        h('li', {}, h('span', { class: 'step-icon' }, icon('check', 18)), h('span', {}, t('iwidget.tailscaleAufDemIPhone', { v1: data.adresse || t('iwidget.deinemPi') }))))));
}
