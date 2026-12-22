// WhatsApp-Agent → Automatisch: Chats ohne täglichen Export aktuell halten – aus der offiziellen App
// „WhatsApp für Mac“ (lokale Datenbank), einem unverschlüsselten iPhone-Backup oder einem Eingangsordner.
// Unter Windows findet Ægis WhatsApp für Windows selbst und sagt ehrlich, ob die Chats dort lesbar sind.
// i18n: all texts from the catalog
import { del, get, patch, post } from '../api.js';
import { clear, confirmDialog, field, h, icon, initials, relTime, toast } from '../ui.js';
import { lazy, locale, t } from '../i18n.js';

const INTERVALS = lazy(() => [[1, t('waauto.jedeMinute')], [5, t('waauto.alle5Minuten')], [15, t('waauto.alle15Minuten')], [60, t('waauto.stuendlich')], [360, t('waauto.alle6Stunden')], [1440, t('waauto.taeglich')]]);
const KIND_ICON = { mac: 'monitor', windows: 'monitor', iphone: 'phone', ordner: 'folder' };
const de = (n) => Number(n || 0).toLocaleString(locale());
const msgs = (n) => `${de(n)} ${Number(n) === 1 ? t('waauto.neueNachricht') : t('waauto.neueNachrichten')}`;
const day = (ts) => (ts ? new Date(ts * 1000).toLocaleDateString(locale(), { timeZone: 'UTC', day: '2-digit', month: '2-digit', year: '2-digit' }) : '–');

async function busy(button, label, work) {
  const old = [...button.childNodes];
  button.disabled = true;
  clear(button, h('span', { class: 'spinner' }), label);
  try { return await work(); } finally { button.disabled = false; clear(button, ...old); }
}

export async function renderAuto(main, pageHead, meta) {
  const data = await get('/whatsapp/auto');
  const page = h('div', { class: 'page wide wa-page wa-auto' });
  const draw = (state) => {
    clear(page,
      ...pageHead('auto', t('waauto.automatischAbgleichen'),
        t('waauto.gisHoltNeueNachrichten')),
      !state.enabled ? h('p', { class: 'note' }, icon('info', 14), h('span', {}, t('waauto.derAutomatischeAbgleichIst'))) : null,
      state.sources.length ? h('div', { class: 'wa-auto-sources' }, state.sources.map((s) => sourceCard(s, state, reload))) : null,
      state.sources.length && state.may_configure
        ? h('details', { class: 'wa-auto-more' }, h('summary', {}, icon('plus', 15), t('waauto.weitereQuelleHinzufuegen')), addPanel(state, reload))
        : addPanel(state, reload),
      whyPanel());
  };
  const reload = async () => draw(await get('/whatsapp/auto'));
  draw(data);
  clear(main, page);
  page.querySelector('.wa-nav a.active')?.scrollIntoView({ inline: 'center', block: 'nearest' });
  return null;
}

function stateLine(source) {
  const st = source.state || {};
  if (!source.here) return h('span', { class: 'muted small' }, icon('monitor', 13), t('waauto.laeuftAufSolangeGis', { host: source.host }));
  if (st.running) return h('span', { class: 'small' }, h('span', { class: 'spinner' }), t('waauto.wirdGeradeAbgeglichen'));
  if (st.error) return h('span', { class: 'small wa-auto-error' }, icon('alert', 13), ` ${st.error}`);
  if (!source.last_run) return h('span', { class: 'muted small' }, t('waauto.nochNichtAbgeglichen'));
  const parts = [t('waauto.zuletzt', { last_run: relTime(source.last_run) })];
  parts.push(st.added ? msgs(st.added) : t('waauto.nichtsNeues'));
  if (st.total_added) parts.push(t('waauto.insgesamtUebernommen', { de: de(st.total_added) }));
  if (source.enabled && source.next_run) parts.push(t('waauto.naechsterAbgleich', { v1: source.next_run * 1000 <= Date.now() ? t('waauto.soon') : t('waauto.at', { time: new Date(source.next_run * 1000).toLocaleTimeString(locale(), { hour: '2-digit', minute: '2-digit' }) }) }));
  return h('span', { class: 'small' }, icon('check', 13), ` ${parts.join(' · ')}`);
}

function sourceCard(source, state, reload) {
  const st = source.state || {};
  const pending = new Map();
  const save = async (changes) => {
    try { await patch(`/whatsapp/auto/sources/${source.id}`, changes); } catch (error) { toast(error.message, 'error'); }
  };
  const runBtn = h('button', {
    class: 'btn primary small', type: 'button', disabled: !source.here,
    onClick: async () => {
      try {
        if (pending.size) await save({ chats: [...pending.values()] });
        const out = await busy(runBtn, t('waauto.gleichtAb'), () => post(`/whatsapp/auto/sources/${source.id}/run`, {}));
        toast(out.result.added ? t('waauto.uebernommen', { msgs: msgs(out.result.added) }) : t('waauto.allesAktuellNichtsNeues'));
        reload();
      } catch (error) { toast(error.message, 'error'); reload(); }
    },
  }, icon('refresh', 14), t('waauto.jetztAbgleichen'));
  const head = h('header', { class: 'wa-auto-head' },
    h('span', { class: 'wa-avatar' }, icon(KIND_ICON[source.kind] || 'folder', 18)),
    h('div', { class: 'wa-auto-title' }, h('strong', {}, source.label), h('span', { class: 'muted small wa-auto-path' }, `${t(`wasource.${source.kind}`, null, source.kind_label)} · ${source.path}`), stateLine(source)),
    h('div', { class: 'wa-auto-actions' },
      h('select', { 'aria-label': t('waauto.takt'), disabled: !source.here, onChange: async (e) => { await save({ interval_min: Number(e.target.value) }); reload(); } },
        INTERVALS.map(([min, label]) => h('option', { value: min, selected: min === source.interval_min }, label)),
        INTERVALS.some(([min]) => min === source.interval_min) ? null : h('option', { value: source.interval_min, selected: true }, t('waauto.alleMin', { interval_min: source.interval_min }))),
      h('label', { class: 'switch', title: source.enabled ? t('waauto.aktiv') : t('waauto.pausiert') },
        h('input', { type: 'checkbox', checked: source.enabled, 'aria-label': t('waauto.automatischAbgleichen'), onChange: async (e) => { await save({ enabled: e.target.checked }); reload(); } }), h('i')),
      runBtn,
      h('button', {
        class: 'icon-btn', type: 'button', title: t('waauto.quelleEntfernen'),
        onClick: async () => {
          if (!await confirmDialog(t('waauto.quelleEntfernen2'), t('waauto.gisGleichtDieseQuelle'), t('waauto.entfernen'))) return;
          await del(`/whatsapp/auto/sources/${source.id}`);
          reload();
        },
      }, icon('trash', 16))));

  const body = [];
  if (source.kind === 'ordner') {
    body.push(h('p', { class: 'small muted' }, t('waauto.legenSieExporteZIP')));
    if (source.chats.length) {
      body.push(h('div', { class: 'table-wrap' }, h('table', { class: 'data compact' },
        h('thead', {}, h('tr', {}, h('th', {}, t('waauto.datei')), h('th', {}, t('waauto.chat')), h('th', { class: 'num' }, t('waauto.nachrichten')), h('th', {}, t('waauto.stand')))),
        h('tbody', {}, source.chats.map((c) => h('tr', {},
          h('td', {}, c.key), h('td', {}, c.title), h('td', { class: 'num' }, de(c.messages)),
          h('td', {}, c.error ? h('span', { class: 'wa-auto-error small' }, c.error) : c.chat_id ? h('span', { class: 'badge ok' }, t('waauto.imported')) : '–')))))));
    }
    if (st.skipped?.length) body.push(h('p', { class: 'note' }, icon('info', 14), h('span', {}, t('waauto.dateiEnBrauchenSie', { skippedCount: st.skipped.length }), st.skipped.map((s) => `${s.file} – ${s.error}`).join(' · '))));
  } else {
    body.push(chatPicker(source, state, pending, save, reload));
  }
  if (st.touched?.length) {
    body.push(h('div', { class: 'wa-auto-touched' }, h('span', { class: 'small muted' }, t('waauto.zuletztAktualisiert')),
      st.touched.map((item) => h('a', { class: 'tag', href: item.contact_id ? `#/whatsapp/kontakt/${item.contact_id}` : '#/whatsapp/kontakte' }, `${item.title} +${de(item.added)}`))));
  }
  return h('article', { class: 'panel glass wa-auto-source' }, head, ...body);
}

function chatPicker(source, state, pending, save, reload) {
  let filter = '';
  let showAll = false;
  const list = h('div', { class: 'wa-auto-list' });
  const counter = h('span', { class: 'small muted' });
  const selectedNow = () => source.chats.filter((c) => (pending.has(c.key) ? pending.get(c.key).selected : c.selected)).length;
  const saveBtn = h('button', {
    class: 'btn small', type: 'button', disabled: true,
    onClick: async () => {
      await busy(saveBtn, t('waauto.speichert'), () => save({ chats: [...pending.values()] }));
      pending.clear();
      toast(t('waauto.auswahlGespeichertDerNaechste'));
      reload();
    },
  }, icon('check', 14), t('waauto.auswahlSpeichern'));
  const mark = (chat, changes) => {
    const entry = pending.get(chat.key) || { key: chat.key };
    pending.set(chat.key, Object.assign(entry, changes));
    saveBtn.disabled = false;
    saveBtn.classList.add('primary');
    counter.textContent = t('waauto.vonChatsAusgewaehlt', { selectedNow: selectedNow(), chatsCount: source.chats.length });
  };
  const row = (chat) => {
    const current = pending.get(chat.key) || {};
    const checked = current.selected ?? chat.selected;
    const box = h('input', { type: 'checkbox', checked, 'aria-label': t('waauto.syncName', { title: chat.title }), onChange: (e) => { mark(chat, { selected: e.target.checked }); relation.disabled = !e.target.checked || !!chat.chat_id; } });
    const relation = h('select', { 'aria-label': t('waauto.beziehungZu', { title: chat.title }), disabled: !checked || !!chat.chat_id || chat.kind === 'gruppe', onChange: (e) => mark(chat, { relation: e.target.value }) },
      Object.entries(state.relations).map(([key, label]) => h('option', { value: key, selected: key === (current.relation || chat.relation) }, t(`warel.${key}`, null, label))));
    return h('label', { class: `wa-auto-chat${checked ? ' on' : ''}` }, box,
      h('span', { class: 'wa-avatar small' }, chat.kind === 'gruppe' ? icon('users', 14) : initials(chat.title || '?')),
      h('span', { class: 'wa-auto-chat-name' }, h('strong', {}, chat.title),
        h('span', { class: 'muted small' }, t('waauto.nachrZuletzt', { v1: chat.kind === 'gruppe' ? t('waauto.gruppe') : (chat.phone || t('waauto.einzelchat')), de: de(chat.messages), day: day(chat.last_ts) }))),
      chat.chat_id ? h('span', { class: 'badge ok' }, t('waauto.inGis')) : chat.kind === 'gruppe' ? h('span', { class: 'tag' }, t('waauto.gruppe')) : relation,
      chat.error ? h('span', { class: 'wa-auto-error small', title: chat.error }, icon('alert', 13)) : null);
  };
  const paint = () => {
    const needle = filter.toLowerCase();
    const rows = source.chats.filter((c) => !needle || c.title.toLowerCase().includes(needle) || (c.phone || '').includes(needle));
    const visible = showAll || needle ? rows : rows.slice(0, 12);
    clear(list, visible.map(row),
      rows.length > visible.length ? h('button', { class: 'btn ghost small', type: 'button', onClick: () => { showAll = true; paint(); } }, t('waauto.alleChatsZeigen', { rowsCount: rows.length })) : null,
      !rows.length ? h('p', { class: 'muted small' }, t('waauto.keinChatPasst')) : null);
    counter.textContent = t('waauto.vonChatsAusgewaehlt', { selectedNow: selectedNow(), chatsCount: source.chats.length });
  };
  const search = h('input', { type: 'search', placeholder: t('waauto.chatSuchen'), 'aria-label': t('waauto.chatSuchen2'), onInput: (e) => { filter = e.target.value; paint(); } });
  const allSingles = h('button', {
    class: 'btn ghost small', type: 'button',
    onClick: () => { source.chats.filter((c) => c.kind === 'einzel').forEach((c) => mark(c, { selected: true })); paint(); },
  }, t('waauto.alleEinzelchatsWaehlen'));
  const newChats = h('label', { class: 'wa-auto-option' },
    h('label', { class: 'switch' }, h('input', { type: 'checkbox', checked: !!source.options.new_chats, onChange: async (e) => { await save({ new_chats: e.target.checked }); } }), h('i')),
    h('span', { class: 'small' }, t('waauto.neueEinzelchatsAutomatischAufnehmen')));
  paint();
  return h('div', { class: 'wa-auto-picker' },
    h('div', { class: 'wa-auto-toolbar' }, h('div', { class: 'wa-search' }, icon('search', 15), search), allSingles, counter, saveBtn),
    list,
    newChats,
    source.state?.new_chats ? h('p', { class: 'note' }, icon('info', 14), h('span', {}, t('waauto.neueChatsSeitDem', { new_chats: source.state.new_chats }))) : null);
}

function addPanel(state, reload) {
  if (!state.may_configure) {
    return h('section', { class: 'panel glass' }, h('h3', {}, icon('monitor', 16), t('waauto.aufDemMacOder')),
      h('p', {}, t('waauto.ihreWhatsAppDatenLiegen')));
  }
  const winFound = state.found.some((f) => f.kind === 'windows');
  const windows = state.platform === 'windows' || (winFound && !state.found.some((f) => f.kind === 'mac'));
  const create = async (button, body) => {
    try {
      await busy(button, t('waauto.wirdEingerichtet'), () => post('/whatsapp/auto/sources', body));
      toast(body.kind === 'ordner' ? t('waauto.eingangsordnerEingerichtet') : t('waauto.gefundenWaehlenSieJetzt'));
      reload();
    } catch (error) { toast(error.message, 'error'); }
  };
  const inbox = h('input', { type: 'text', value: state.inbox });
  const inboxBtn = h('button', { class: 'btn', type: 'button', onClick: () => create(inboxBtn, { kind: 'ordner', path: inbox.value }) }, icon('plus', 15), t('waauto.ordnerBeobachten'));
  const cards = [];

  const mac = state.found.find((f) => f.kind === 'mac');
  const wins = state.found.filter((f) => f.kind === 'windows');
  if (windows || wins.length) cards.push(windowsCard(state, wins, create, reload, inbox, inboxBtn));
  if (!windows && (mac || state.platform === 'mac' || !wins.length)) {
    const macPath = h('input', { type: 'text', placeholder: '~/Library/Group Containers/group.net.whatsapp.WhatsApp.shared', value: mac?.path || '' });
    const macBtn = h('button', { class: 'btn primary', type: 'button', disabled: mac?.configured, onClick: () => create(macBtn, { kind: 'mac', path: macPath.value }) },
      icon('plus', 15), mac?.configured ? t('waauto.eingerichtet') : t('waauto.whatsappFuerMacVerbinden'));
    cards.push(h('section', { class: `panel glass wa-auto-option-card${mac ? ' found' : ''}` },
      h('h3', {}, icon('monitor', 16), t('waauto.whatsappFuerMac'), h('span', { class: 'badge ok' }, t('waauto.recommended'))),
      mac ? h('p', { class: 'small' }, icon('check', 13), t('waauto.aufDiesemMacGefunden')) : null,
      h('ol', { class: 'small' },
        h('li', {}, t('waauto.offizielleAppWhatsAppFuer')),
        h('li', {}, t('waauto.mitDemTelefonVerknuepfen')),
        h('li', {}, t('waauto.hierVerbindenUndDie'))),
      field(t('waauto.ordner'), macPath, t('waauto.leerLassenFuerDen')), macBtn,
      h('p', { class: 'small muted' }, t('waauto.fragtMacOSNachZugriff'))));
  }

  const backups = state.found.filter((f) => f.kind === 'iphone');
  const backupPath = h('input', { type: 'text', placeholder: windows ? '%USERPROFILE%\\Apple\\MobileSync\\Backup\\…' : '~/Library/Application Support/MobileSync/Backup/…', value: (backups.find((b) => !b.encrypted && !b.configured) || backups.find((b) => !b.encrypted))?.path || '' });
  const backupDone = backups.length > 0 && backups.every((b) => b.encrypted || b.configured) && backups.some((b) => b.configured);
  const backupBtn = h('button', { class: `btn${windows && backups.some((b) => !b.encrypted && !b.configured) ? ' primary' : ''}`, type: 'button', disabled: backupDone, onClick: () => create(backupBtn, { kind: 'iphone', path: backupPath.value }) }, icon('plus', 15), backupDone ? t('waauto.eingerichtet') : t('waauto.backupVerwenden'));
  cards.push(h('section', { class: `panel glass wa-auto-option-card wa-auto-backup${backups.some((b) => !b.encrypted) ? ' found' : ''}` },
    h('h3', {}, icon('phone', 16), windows ? t('waauto.iphoneBackupAppleGeraete') : t('waauto.iphoneBackupImFinder'),
      windows && backups.some((b) => !b.encrypted) ? h('span', { class: 'badge ok' }, t('waauto.recommended')) : null),
    h('p', { class: 'small' }, windows
      ? t('waauto.aufDemPCDer')
      : t('waauto.einUnverschluesseltesBackupEnthaelt')),
    backups.length ? h('ul', { class: 'small wa-auto-found' }, backups.map((b) => h('li', {}, icon(b.encrypted ? 'lock' : 'check', 13), ` ${b.label}${b.encrypted ? t('waauto.verschluesseltNichtLesbar') : b.configured ? t('waauto.eingerichtet2') : ''}`))) : h('p', { class: 'small muted' }, t('waauto.keinBackupAufDiesem')),
    field(t('waauto.backupOrdner'), backupPath), backupBtn));

  const suggestions = state.inbox_suggestions || [];
  cards.push(h('section', { class: 'panel glass wa-auto-option-card wa-auto-inbox' },
    h('h3', {}, icon('folder', 16), t('waauto.eingangsordnerFuerExporte')),
    h('p', { class: 'small' }, windows
      ? t('waauto.ohneKabelAufDem')
      : t('waauto.fuerAndroidOderOhne')),
    field(t('waauto.ordner'), inbox),
    suggestions.length ? h('div', { class: 'wa-auto-suggest' }, h('span', { class: 'small muted' }, t('waauto.aufDiesemRechner')),
      suggestions.map((c) => h('button', { class: 'tag', type: 'button', title: c.path, onClick: () => { inbox.value = c.path; inbox.focus(); } }, icon('folder', 12), ` ${c.label}`))) : null,
    inboxBtn));
  return h('div', { class: 'wa-howto wa-auto-add' }, cards);
}

const WIN_STATE = lazy(() => ({
  lesbar: ['check', t('waauto.gefundenDieChatsSind')],
  verschluesselt: ['lock', t('waauto.gefundenDieChatsLiegen')],
  webspeicher: ['lock', t('waauto.gefundenDieChatsLiegen2')],
  leer: ['info', t('waauto.gefundenAberNochOhne')],
  gesperrt: ['alert', t('waauto.gefundenWindowsVerweigertGerade')],
}));

function windowsCard(state, wins, create, reload, inbox, inboxBtn) {
  const readable = wins.find((w) => w.readable);
  const rescan = h('button', { class: 'btn ghost small', type: 'button', onClick: () => busy(rescan, t('waauto.sucht'), reload) }, icon('refresh', 14), t('waauto.erneutSuchen'));
  const body = [];
  if (!wins.length) {
    body.push(h('p', { class: 'small' }, icon('info', 13), t('waauto.aufDiesemPCIst')),
      h('p', { class: 'small muted' }, t('waauto.auchInstalliertWuerdeEs')));
  }
  for (const w of wins) {
    const [ico, line] = WIN_STATE[w.status] || ['info', t('waauto.gefunden')];
    body.push(h('div', { class: `wa-auto-win ${w.readable ? 'ok' : 'locked'}` },
      h('p', { class: 'small' }, icon(ico, 13), h('strong', {}, ` ${w.label}: `), line),
      h('p', { class: 'small muted wa-auto-path' }, w.path),
      w.readable ? null : h('p', { class: 'small' }, w.reason)));
  }
  if (readable) {
    const btn = h('button', { class: 'btn primary', type: 'button', disabled: readable.configured, onClick: () => create(btn, { kind: 'windows', path: readable.path }) },
      icon('plus', 15), readable.configured ? t('waauto.eingerichtet') : t('waauto.whatsappFuerWindowsVerbinden'));
    body.push(btn);
  } else if (wins.length) {
    const backup = state.found.find((f) => f.kind === 'iphone' && !f.encrypted && !f.configured);
    const covered = state.sources.some((src) => src.here && src.kind !== 'windows');
    const go = covered && !backup ? null : h('button', {
      class: 'btn primary small', type: 'button',
      onClick: () => (backup ? create(go, { kind: 'iphone', path: backup.path }) : create(go, { kind: 'ordner', path: inbox.value })),
    }, icon('plus', 14), backup ? t('waauto.iphoneBackupVerwenden') : t('waauto.eingangsordnerEinrichten'));
    body.push(h('div', { class: 'wa-auto-fallback' },
      h('p', { class: 'small' }, h('strong', {}, covered ? t('waauto.schonErledigt') : t('waauto.soGehtEsTrotzdem')), covered && !backup
        ? t('waauto.gisGleichtHierUeber', { map: state.sources.filter((src) => src.here && src.kind !== 'windows').map((src) => t('waauto.quoted', { label: src.label })).join(t('waauto.and')) })
        : backup
        ? t('waauto.aufDiesemPCLiegt', { label: backup.label })
        : t('waauto.iphoneBackupUeberApple')),
      h('div', { class: 'wa-auto-fallback-actions' }, go, rescan)));
  }
  if (!wins.length || readable) body.push(rescan);
  return h('section', { class: `panel glass wa-auto-option-card wa-auto-windows${readable ? ' found' : wins.length ? ' locked' : ''}` },
    h('h3', {}, icon('monitor', 16), t('waauto.whatsappFuerWindows'), readable ? h('span', { class: 'badge ok' }, t('waauto.readable')) : wins.length ? h('span', { class: 'badge' }, t('waauto.verschluesselt')) : null),
    ...body);
}

function whyPanel() {
  return h('details', { class: 'panel glass wa-auto-why' },
    h('summary', {}, icon('shield', 15), t('waauto.warumKeinWhatsAppAPI')),
    h('ul', { class: 'principles' },
      h('li', {}, icon('check', 15), h('span', {}, t('waauto.fuerPrivateNummernGibt'))),
      h('li', {}, icon('check', 15), h('span', {}, t('waauto.inoffizielleClientsNachgebautesWhatsApp'))),
      h('li', {}, icon('check', 15), h('span', {}, t('waauto.gisLiestDeshalbNur'))),
      h('li', {}, icon('check', 15), h('span', {}, t('waauto.gisSendetWeiterhinNie')))));
}
