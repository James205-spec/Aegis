// E-Mail-Entwürfe: Antwort, Antwort an alle, Weiterleitung oder neue Mail von der KI vorformulieren lassen – je nach
// Modus vom lokalen Modell oder über die API. Ægis sendet nie von selbst: erst „Prüfen & freigeben“, dann öffnet der
// Nutzer die Mail im eigenen Mailprogramm (mailto oder .eml) und sendet sie dort.
// i18n: all texts from the catalog
import { del, get, patch, post, put } from '../api.js';
import { state } from '../app.js';
import { clear, confirmDialog, h, icon, relTime, toast } from '../ui.js';
import { fromServer, lazy, locale, t } from '../i18n.js';

export const TONES = lazy(() => [['', t('maildraft.passend')], ['kurz', t('maildraft.kurz')], ['freundlich', t('maildraft.freundlich')], ['foermlich', t('maildraft.foermlichSie')], ['locker', t('maildraft.lockerDu')], ['ausfuehrlich', t('maildraft.ausfuehrlich')]]);
const KIND_ICON = { antwort: 'send', allen: 'users', weiterleiten: 'share', neu: 'edit' };
const STATUS_CLASS = { entwurf: 'pending', freigegeben: 'ok', gesendet: 'ok', verworfen: '' };

async function busy(button, label, work) {
  const old = [...button.childNodes];
  button.disabled = true;
  clear(button, h('span', { class: 'spinner' }), label);
  try { return await work(); } finally { button.disabled = false; clear(button, ...old); }
}

// --- Wer schreibt? Plakette (alle) bzw. Schalter API | Lokal (Administratoren) --------------------------------------
let modelCache = null;
export async function modelInfo(fresh = false) {
  if (!modelCache || fresh) modelCache = await get('/mails/entwurf-modell');
  return modelCache;
}

export function modelBadge(info, onSwitch) {
  const wrap = h('div', { class: 'md-model' });
  const paint = (data) => {
    const pill = h('span', { class: `md-model-pill ${data.mode === 'lokal' ? 'is-lokal' : 'is-api'}${data.ready ? '' : ' not-ready'}`, title: modelHint(data) },
      icon(data.mode === 'lokal' ? 'shield' : 'globe', 13), h('span', {}, data.ready ? data.label : t('maildraft.ohneModell', { v1: data.mode === 'lokal' ? t('maildraft.lokal') : 'API' })));
    if (!data.may_switch) { clear(wrap, pill); return; }
    const button = (mode, glyph, label, title) => h('button', {
      type: 'button', role: 'radio', class: (mode === 'lokal') === (data.mode === 'lokal') ? 'active' : '', 'aria-checked': (mode === 'lokal') === (data.mode === 'lokal') ? 'true' : 'false', title,
      onClick: async () => {
        if ((mode === 'lokal') === (data.mode === 'lokal')) return;
        switcher.classList.add('busy');
        try {
          const result = await post('/lokal/modus', { mode, model: '' });
          (result.notes || []).forEach((note) => toast(note));
          state.features = { ...state.features, lokal: mode === 'lokal' };
          window.dispatchEvent(new CustomEvent('aegis:lokal'));
          const next = await modelInfo(true);
          paint(next);
          toast(mode === 'lokal' ? t('maildraft.lokalModusSchreibtDie', { label: next.label }) : t('maildraft.apiModusSchreibtDie', { label: next.label }), 'ok');
          onSwitch?.(next);
        } catch (error) { toast(error.message, 'error'); } finally { switcher.classList.remove('busy'); }
      },
    }, icon(glyph, 13), h('span', {}, label));
    const switcher = h('div', { class: `mode-switch${data.mode === 'lokal' ? ' is-lokal' : ''}`, role: 'radiogroup', 'aria-label': t('maildraft.entwuerfeSchreibenAPIOder') },
      button('standard', 'globe', 'API', t('maildraft.apiEinCloudModell')),
      button('lokal', 'shield', t('maildraft.lokal'), t('maildraft.lokalDasModellAuf')));
    clear(wrap, switcher, pill);
  };
  paint(info);
  return wrap;
}

// The server explains who writes the draft; fixed sentences are translated while their German is unchanged.
function modelHint(info) {
  if (info.mode === 'lokal') return info.ready ? fromServer('maildraft.hint.localReady', info.hint) : fromServer('maildraft.hint.localMissing', info.hint);
  if (!info.ready) return fromServer('maildraft.hint.apiMissing', info.hint);
  return info.provider ? t('maildraft.hint.apiReady', { provider: info.provider }) : info.hint;
}

function toneSelect(value = '') {
  return h('select', { class: 'md-tone', 'aria-label': t('maildraft.ton') }, TONES.map(([id, label]) => h('option', { value: id, selected: id === (value || '') }, label)));
}

const splitAddresses = (text) => text.split(/[,;]\s*/).map((s) => s.trim()).filter(Boolean);

// --- Schnell-Antwort unter einer Mail: „Was soll rein?“ + Ton → Entwurf -------------------------------------------------
export function replyBox(mail, { onDraft, compact = false } = {}) {
  const box = h('section', { class: `md-quick glass${compact ? ' compact' : ''}` });
  const wish = h('input', { type: 'text', class: 'md-wish', placeholder: t('maildraft.wasSollInDie'), 'aria-label': t('maildraft.anweisungFuerDieAntwort') });
  const tone = toneSelect();
  const kinds = h('div', { class: 'segmented md-kinds', role: 'tablist' });
  let kind = 'antwort';
  [['antwort', t('maildraft.antworten')], ['allen', t('maildraft.allenAntworten')], ['weiterleiten', t('maildraft.weiterleiten')]].forEach(([id, label]) => kinds.append(h('button', {
    type: 'button', class: id === kind ? 'active' : '', onClick: (e) => { kind = id; kinds.querySelectorAll('button').forEach((b) => b.classList.toggle('active', b === e.currentTarget)); },
  }, icon(KIND_ICON[id], 13), label)));
  const go = h('button', {
    class: 'btn primary', type: 'button',
    onClick: async (e) => {
      try {
        const draft = await busy(e.currentTarget, t('maildraft.schreibt'), () => post('/mails/entwuerfe', { art: kind, mail_id: mail.id, anweisung: wish.value.trim(), ton: tone.value }));
        toast(t('maildraft.entwurfFertigNichtsGesendet', { model_label: draft.model_label }), 'ok');
        onDraft?.(draft);
      } catch (error) { toast(error.message, 'error'); }
    },
  }, icon('spark', 15), t('maildraft.entwurfSchreiben'));
  wish.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); go.click(); } });
  const badge = h('div', { class: 'md-quick-model' });
  modelInfo().then((info) => clear(badge, modelBadge(info))).catch(() => {});
  clear(box,
    h('header', { class: 'md-quick-head' }, h('strong', {}, icon('spark', 15), t('maildraft.antwortVorformulieren')), h('span', { class: 'grow' }), badge),
    kinds,
    h('div', { class: 'md-quick-row' }, wish, tone, go));
  return box;
}

// --- Der Entwurf: bearbeiten, neu formulieren, freigeben, öffnen ---------------------------------------------------
export function composer(draft, { onChange, onClose, showOriginal = false } = {}) {
  const root = h('section', { class: `md-composer glass st-${draft.status}` });
  const paint = (d) => {
    draft = d;
    const locked = d.status === 'gesendet' || d.status === 'verworfen';
    const to = h('input', { type: 'text', value: d.to.join(', '), placeholder: t('maildraft.toPlaceholder'), 'aria-label': t('maildraft.anText'), disabled: locked });
    const cc = h('input', { type: 'text', value: d.cc.join(', '), placeholder: 'optional', 'aria-label': t('maildraft.cc'), disabled: locked });
    const subject = h('input', { type: 'text', value: d.subject, 'aria-label': t('maildraft.betreff'), disabled: locked });
    const body = h('textarea', { class: 'md-body', rows: 14, 'aria-label': t('maildraft.text'), disabled: locked }, d.body);
    const fit = () => { body.style.height = 'auto'; body.style.height = `${Math.min(460, Math.max(200, body.scrollHeight + 4))}px`; };
    setTimeout(fit, 0);
    body.addEventListener('input', fit);
    const changes = () => ({ an: splitAddresses(to.value), cc: splitAddresses(cc.value), betreff: subject.value, text: body.value });
    const dirty = () => JSON.stringify(changes()) !== JSON.stringify({ an: d.to.map((a) => a), cc: d.cc, betreff: d.subject, text: d.body });
    const save = async (quiet = false) => {
      if (!dirty()) return d;
      const next = await patch(`/mails/entwuerfe/${d.id}`, changes());
      if (!quiet) toast(next.status === 'entwurf' && d.status === 'freigegeben' ? t('maildraft.geaendertBitteNeuFreigeben') : t('maildraft.gespeichert'));
      onChange?.(next);
      return next;
    };
    [to, cc, subject, body].forEach((el) => el.addEventListener('change', () => save(true).then((next) => { if (next.status !== d.status) paint(next); else draft = next; d = next; }).catch((e) => toast(e.message, 'error'))));

    const variants = d.variants.length > 1 && !locked ? h('div', { class: 'segmented md-variants', role: 'tablist', 'aria-label': t('maildraft.varianten') },
      d.variants.map((v, i) => h('button', {
        type: 'button', class: v.text === d.body ? 'active' : '', title: t('maildraft.dieseVarianteUebernehmen'),
        onClick: async (e) => {
          body.value = v.text; fit();
          e.currentTarget.parentElement.querySelectorAll('button').forEach((b) => b.classList.toggle('active', b === e.currentTarget));
          try { const next = await save(true); d = next; draft = next; } catch (error) { toast(error.message, 'error'); }
        },
      }, t('maildraft.variante', { v1: i + 1, ton: v.ton })))) : null;

    const wish = h('input', { type: 'text', placeholder: t('maildraft.aendernZBKuerzer'), 'aria-label': t('maildraft.neuFormulierenMitAnweisung') });
    const tone = toneSelect(d.tone);
    const rewrite = h('button', {
      class: 'btn small', type: 'button',
      onClick: async (e) => {
        try {
          await save(true);
          const next = await busy(rewrite, t('maildraft.formuliert'), () => post(`/mails/entwuerfe/${d.id}/neu-formulieren`, { anweisung: wish.value.trim(), ton: tone.value }));
          toast(t('maildraft.neuFormuliert', { model_label: next.model_label }), 'ok');
          onChange?.(next); paint(next);
        } catch (error) { toast(error.message, 'error'); }
      },
    }, icon('refresh', 14), t('maildraft.neuFormulieren'));
    wish.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); rewrite.click(); } });

    const approve = h('button', {
      class: 'btn primary', type: 'button',
      onClick: async (e) => {
        const recipients = splitAddresses(to.value);
        if (!recipients.length) { toast(t('maildraft.bitteEinenEmpfaengerEintragen'), 'error'); to.focus(); return; }
        if (!await confirmDialog(t('maildraft.entwurfFreigeben'), t('maildraft.anGisSendetNichts', { recipients: recipients.join(', '), value: subject.value }), t('maildraft.freigeben'))) return;
        try {
          const next = await busy(approve, t('maildraft.gibtFrei'), () => post(`/mails/entwuerfe/${d.id}/freigeben`, changes()));
          toast(t('maildraft.freigegebenJetztImMailprogramm'), 'ok');
          onChange?.(next); paint(next);
        } catch (error) { toast(error.message, 'error'); }
      },
    }, icon('check', 15), t('maildraft.pruefenFreigeben'));
    const discard = h('button', {
      class: 'btn ghost small', type: 'button',
      onClick: async () => {
        if (!await confirmDialog(t('maildraft.entwurfVerwerfen'), t('maildraft.derEntwurfVerschwindetAus'), t('maildraft.verwerfen'))) return;
        const next = await post(`/mails/entwuerfe/${d.id}/verwerfen`, {});
        toast(t('maildraft.verworfen')); onChange?.(next); paint(next); onClose?.();
      },
    }, icon('x', 14), t('maildraft.verwerfen'));

    const copy = h('button', {
      class: 'btn small', type: 'button',
      onClick: async () => {
        try { await navigator.clipboard.writeText(`${d.subject}\n\n${d.body}`); toast(t('maildraft.betreffUndTextKopiert'), 'ok'); } catch { toast(t('maildraft.kopierenGingNichtBitte'), 'error'); }
      },
    }, icon('copy', 14), t('maildraft.textKopieren'));
    const smtp = h('button', {
      class: 'btn small', type: 'button', hidden: true,
      onClick: async (e) => {
        if (!await confirmDialog(t('maildraft.jetztWirklichSenden'), t('maildraft.gisSendetUeberDas', { subject: d.subject, to: d.to.join(', ') }), t('maildraft.senden'))) return;
        try { const next = await busy(smtp, t('maildraft.sendet'), () => post(`/mails/entwuerfe/${d.id}/senden`, {})); toast(t('maildraft.gesendet'), 'ok'); onChange?.(next); paint(next); } catch (error) { toast(error.message, 'error'); }
      },
    }, icon('send', 14), t('maildraft.ueberFirmenpostfachSenden'));
    modelInfo().then((info) => { smtp.hidden = !info.smtp; if (info.smtp_from) smtp.title = t('maildraft.absender', { smtp_from: info.smtp_from }); }).catch(() => {});
    const sent = h('button', {
      class: 'btn ghost small', type: 'button', title: t('maildraft.imMailprogrammGesendetDann'),
      onClick: async () => { const next = await post(`/mails/entwuerfe/${d.id}/gesendet`, {}); toast(t('maildraft.alsGesendetMarkiert')); onChange?.(next); paint(next); },
    }, icon('check', 14), t('maildraft.habeIchGesendet'));

    const released = d.status === 'freigegeben';
    const head = h('header', { class: 'md-head' },
      h('span', { class: 'md-kind' }, icon(KIND_ICON[d.kind] || 'edit', 15), t(`maildraftkind.${d.kind}`, null, d.kind_label)),
      h('span', { class: `badge ${STATUS_CLASS[d.status] || ''}` }, t(`maildraftstatus.${d.status}`, null, d.status_label)),
      h('span', { class: 'md-by muted small', title: t('maildraft.werDenTextGeschrieben') }, icon(d.mode === 'lokal' ? 'shield' : d.model_label.startsWith('Vorlage') ? 'edit' : 'globe', 12), ` ${d.model_label}`),
      h('span', { class: 'grow' }),
      h('span', { class: 'muted small' }, relTime(d.updated_at)));
    const fields = h('div', { class: 'md-fields' },
      d.from_addr ? h('label', {}, h('span', {}, t('maildraft.vonText')), h('span', { class: 'md-from muted' }, d.from_addr)) : null,
      h('label', {}, h('span', {}, t('maildraft.anText')), to),
      h('label', { class: d.cc.length || d.kind === 'allen' ? '' : 'md-cc-hidden' }, h('span', {}, t('maildraft.cc')), cc),
      h('label', {}, h('span', {}, t('maildraft.betreff')), subject));
    const ccToggle = !d.cc.length && d.kind !== 'allen' && !locked ? h('button', { class: 'linkish small', type: 'button', onClick: (e) => { fields.querySelector('.md-cc-hidden')?.classList.remove('md-cc-hidden'); e.currentTarget.remove(); } }, t('maildraft.cc2')) : null;

    clear(root,
      head,
      showOriginal && d.mail ? h('a', { class: 'md-orig small', href: `#/mails/mail/${d.mail_id}` }, icon('mail', 13), t('maildraft.antwortAufVon', { subject: d.mail.subject, v2: d.mail.from_name || d.mail.from_addr })) : null,
      fields, ccToggle, variants, body,
      locked ? null : h('div', { class: 'md-rewrite' }, wish, tone, rewrite),
      released ? h('div', { class: 'md-release' },
        h('p', {}, icon('check', 15), h('span', {}, h('b', {}, t('maildraft.freigegeben')), t('maildraft.oeffnenSieDieMail'))),
        h('div', { class: 'md-actions' },
          h('a', { class: 'btn primary', href: d.mailto }, icon('mail', 15), t('maildraft.imMailprogrammOeffnen')),
          h('a', { class: 'btn small', href: d.eml_url, download: '' }, icon('download', 14), t('maildraft.downloadEml')),
          copy, smtp, h('span', { class: 'grow' }), sent)) : null,
      d.status === 'gesendet' ? h('p', { class: 'note md-done' }, icon('check', 14), h('span', {}, d.sent_via === 'smtp' ? t('maildraft.ueberDasFirmenpostfachGesendet', { sent_at: relTime(d.sent_at) }) : t('maildraft.alsGesendetMarkiert2', { sent_at: relTime(d.sent_at) }))) : null,
      d.status === 'entwurf' ? h('footer', { class: 'md-actions' }, approve, discard, h('span', { class: 'grow' }),
        h('span', { class: 'muted small md-never' }, icon('shield', 13), t('maildraft.gisSendetNieVon'))) : null);
  };
  paint(draft);
  return root;
}

// --- Seite: ein Entwurf --------------------------------------------------------------------------------------------
export async function renderDraft(main, id, pageHead) {
  const page = h('div', { class: 'page wide mail-page md-page' });
  const draft = await get(`/mails/entwuerfe/${id}`);
  const original = draft.mail_id ? await get(`/mails/mail/${draft.mail_id}`).catch(() => null) : null;
  const overview = (await get('/mails/overview')).stats;
  clear(page, ...pageHead('entwuerfe', draft.kind === 'neu' ? t('maildraft.neueMail') : draft.subject || t('maildraft.entwurf'), t('maildraft.vorformuliertVonDerKI'), overview),
    h('div', { class: original ? 'md-split' : '' },
      composer(draft, { onClose: () => { location.hash = '#/mails/entwuerfe'; } }),
      original ? h('aside', { class: 'md-original glass' },
        h('header', {}, h('span', { class: 'muted small' }, t('maildraft.urspruenglicheMail')), h('a', { class: 'small', href: `#/mails/mail/${original.id}` }, t('common.open'))),
        h('strong', {}, original.subject || t('maildraft.ohneBetreff')),
        h('span', { class: 'muted small' }, `${original.from_name || original.from_addr} · ${original.ts ? new Date(original.ts * 1000).toLocaleString(locale()) : ''}`),
        h('div', { class: 'md-original-body' }, original.body)) : null));
  clear(main, page);
  return null;
}

// --- Seite: neue Mail -------------------------------------------------------------------------------------------------
export async function renderNew(main, query, pageHead) {
  const page = h('div', { class: 'page mail-page md-page' });
  const info = await modelInfo(true);
  const overview = (await get('/mails/overview')).stats;
  const to = h('input', { type: 'text', placeholder: t('maildraft.toPlaceholderFull'), 'aria-label': t('maildraft.anText'), value: query.get('an') || '' });
  const subject = h('input', { type: 'text', placeholder: t('maildraft.optionalSonstSchlaegtDie'), 'aria-label': t('maildraft.betreff') });
  const wish = h('textarea', { rows: 5, placeholder: t('maildraft.worumGehtEsZ'), 'aria-label': t('maildraft.worumGehtEs') });
  const tone = toneSelect(info.prefs?.tone || '');
  const go = h('button', {
    class: 'btn primary', type: 'button',
    onClick: async (e) => {
      try {
        const draft = await busy(e.currentTarget, t('maildraft.schreibt'), () => post('/mails/entwuerfe', { art: 'neu', an: splitAddresses(to.value), betreff: subject.value.trim(), anweisung: wish.value.trim(), ton: tone.value }));
        toast(t('maildraft.entwurfFertig', { model_label: draft.model_label }), 'ok');
        location.hash = `#/mails/entwurf/${draft.id}`;
      } catch (error) { toast(error.message, 'error'); }
    },
  }, icon('spark', 15), t('maildraft.entwurfSchreibenLassen'));
  clear(page, ...pageHead('entwuerfe', t('maildraft.neueMailVorformulieren'), t('maildraft.sagenSieKurzWorum'), overview),
    h('section', { class: 'panel glass md-new' },
      h('header', { class: 'md-quick-head' }, h('strong', {}, icon('edit', 15), t('maildraft.neueMail')), h('span', { class: 'grow' }), modelBadge(info)),
      h('div', { class: 'md-fields' }, h('label', {}, h('span', {}, t('maildraft.anText')), to), h('label', {}, h('span', {}, t('maildraft.betreff')), subject)),
      h('label', { class: 'md-wish-block' }, h('span', {}, t('maildraft.worumGehtEs')), wish),
      h('div', { class: 'md-actions' }, h('label', { class: 'md-tone-label small muted' }, t('maildraft.ton2'), tone), h('span', { class: 'grow' }), go),
      h('p', { class: 'note' }, icon('info', 14), h('span', {}, modelHint(info)))));
  clear(main, page);
  setTimeout(() => (to.value ? wish : to).focus(), 0);
  return null;
}

// --- Seite: alle Entwürfe + Unterschrift ------------------------------------------------------------------------------
export async function renderDrafts(main, query, pageHead) {
  let status = query.get('status') || 'offen';
  const page = h('div', { class: 'page wide mail-page md-page' });
  const draw = async () => {
    const [data, overview, info] = await Promise.all([get(`/mails/entwuerfe?status=${status}`), get('/mails/overview'), modelInfo(true)]);
    const c = data.counts || {};
    const filter = h('div', { class: 'segmented', role: 'tablist' }, [['offen', t('maildraft.offen', { v1: (c.entwurf || 0) + (c.freigegeben || 0) })], ['gesendet', t('maildraft.gesendet2', { v1: c.gesendet || 0 })], ['verworfen', t('maildraft.verworfen2')], ['alle', t('maildraft.alle')]].map(([key, label]) => h('button', {
      type: 'button', class: key === status ? 'active' : '', onClick: () => { status = key; history.replaceState(null, '', `#/mails/entwuerfe?status=${key}`); draw(); },
    }, label)));
    clear(page,
      ...pageHead('entwuerfe', t('maildraft.entwuerfe'), t('maildraft.antwortenUndNeueMails'), overview.stats,
        h('a', { class: 'btn primary', href: '#/mails/neu' }, icon('edit', 15), t('maildraft.neueMail'))),
      h('div', { class: 'mail-toolbar' }, filter, h('span', { class: 'grow' }), modelBadge(info, () => draw())),
      data.items.length ? h('div', { class: 'md-list' }, data.items.map(draftCard))
        : h('div', { class: 'empty glass' }, icon('edit', 28), h('h2', {}, status === 'offen' ? t('maildraft.keineOffenenEntwuerfe') : t('maildraft.nichtsHier')),
          h('p', { class: 'muted' }, t('maildraft.oeffnenSieEineMail'))),
      prefsPanel(info.prefs || {}));
  };
  await draw();
  clear(main, page);
  return null;
}

function draftCard(d) {
  const own = (d.body || '').split(/\n\n(?:Am .{3,60} schrieb|---------- Weitergeleitete)/)[0];
  return h('a', { class: `md-card glass st-${d.status}`, href: `#/mails/entwurf/${d.id}` },
    h('span', { class: 'md-card-icon' }, icon(KIND_ICON[d.kind] || 'edit', 16)),
    h('div', { class: 'md-card-main' },
      h('div', { class: 'md-card-top' }, h('strong', {}, d.subject || t('maildraft.ohneBetreff')), h('span', { class: `badge ${STATUS_CLASS[d.status] || ''}` }, t(`maildraftstatus.${d.status}`, null, d.status_label))),
      h('span', { class: 'muted small' }, [t('maildraft.anText2', { v1: d.to.join(', ') || '–' }), t(`maildraftkind.${d.kind}`, null, d.kind_label), d.author === 'chat' ? t('maildraft.ausDemChat') : d.author === 'telegram' ? t('maildraft.ueberTelegram') : null].filter(Boolean).join(' · ')),
      h('span', { class: 'md-card-text' }, own.replace(/\s+/g, ' ').slice(0, 180))),
    h('div', { class: 'md-card-side' }, h('span', { class: 'md-by small' }, icon(d.mode === 'lokal' ? 'shield' : 'globe', 12), ` ${d.model_label}`), h('span', { class: 'muted small' }, relTime(d.updated_at))));
}

function prefsPanel(prefs) {
  const signature = h('textarea', { rows: 3, placeholder: 'Robin Falk\nNordlicht GmbH · 0431 123456', 'aria-label': t('maildraft.unterschrift') }, prefs.signature || '');
  const tone = toneSelect(prefs.tone || '');
  const addresses = h('input', { type: 'text', value: (prefs.addresses || []).join(', '), placeholder: t('maildraft.weitereEigeneAdressenDurch'), 'aria-label': t('maildraft.eigeneAdressen') });
  return h('section', { class: 'panel glass md-prefs' }, h('h3', {}, icon('pen', 16), t('maildraft.unterschriftUndTon')),
    h('p', { class: 'muted small' }, t('maildraft.giltFuerAlleEntwuerfe')),
    h('div', { class: 'md-fields' }, h('label', {}, h('span', {}, t('maildraft.unterschrift')), signature), h('label', {}, h('span', {}, t('maildraft.standardTon')), tone), h('label', {}, h('span', {}, t('maildraft.eigeneAdressen')), addresses)),
    h('div', { class: 'md-actions' }, h('span', { class: 'grow' }), h('button', {
      class: 'btn small', type: 'button',
      onClick: async () => {
        try {
          await put('/mails/einstellungen', { unterschrift: signature.value, ton: tone.value, adressen: addresses.value });
          modelCache = null;
          toast(t('maildraft.gespeichert'), 'ok');
        } catch (error) { toast(error.message, 'error'); }
      },
    }, icon('check', 14), t('common.save'))));
}

export async function deleteDraft(id) { return del(`/mails/entwuerfe/${id}`); }
