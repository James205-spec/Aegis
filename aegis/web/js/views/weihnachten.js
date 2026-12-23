// Christmas (#/weihnachten): advent calendar, gift ideas from the knowledge net (/geschenke) and greetings over Telegram
// (/gruesse). Server: aegis/weihnachten. In December in the sidebar and on the start page; the address works all year.
// i18n: all texts from the catalog
import { del, get, patch, post } from '../api.js';
import { locale, t, tn } from '../i18n.js';
import { onLongPress } from '../native.js';
import { actionSheet, clear, confirmDialog, field, h, icon, modal, num, promptDialog, toast, whenDropdownsClosed } from '../ui.js';
import { winterSurprise } from '../winter.js';

const TABS = [['', 'calendar', 'xmas.calendar'], ['geschenke', 'gift', 'xmas.gifts'], ['gruesse', 'telegram', 'xmas.greetings']];
const OCCASIONS = ['weihnachten', 'neujahr', 'geburtstag', 'einfach_so'];
const TONES = ['herzlich', 'locker', 'foermlich', 'gereimt'];
const STATUS = ['idee', 'besorgt', 'verschenkt'];
// The doors hang in a mixed order, the same one every time
const ORDER = [7, 18, 3, 22, 11, 14, 24, 5, 16, 9, 20, 1, 12, 23, 6, 17, 2, 10, 19, 8, 13, 4, 21, 15];
const TIP_ICONS = { netz: 'network', start: 'home', profil: 'user', team: 'users', auftraege: 'clock', wissen: 'book', verkehrskameras: 'cctv', seitenleiste: 'settings', radar: 'pulse', skills: 'spark', lokal: 'cpu', aufgaben: 'tasks', weihnachten: 'gift', chat: 'chat' };
const doorIcon = (door) => (door.ask ? 'chat' : door.extra === 'sterne' ? 'star' : door.extra ? 'snow' : TIP_ICONS[(door.link || '').replace(/^#\//, '').split(/[/?]/)[0]] || 'spark');

const options = (keys, prefix) => keys.map((key) => h('option', { value: key }, t(`${prefix}.${key}`)));
const when = (seconds) => new Date(seconds * 1000).toLocaleString(locale(), { dateStyle: 'medium', timeStyle: 'short' });
async function busy(button, run) {
  button.disabled = true; button.classList.add('busy');
  try { return await run(); } catch (error) { toast(error.message, 'error'); return null; } finally { button.disabled = false; button.classList.remove('busy'); }
}

export async function renderWeihnachten(main, parts = [], query = new URLSearchParams()) {
  const tab = TABS.some(([id]) => id === parts[0]) ? parts[0] : '';
  const body = h('div', { class: 'xm-body' });
  const page = h('div', { class: 'page xmas' },
    h('div', { class: 'page-head' }, h('div', {}, h('h1', {}, t('xmas.title')), h('p', { class: 'muted' }, t(tab === 'geschenke' ? 'xmas.giftsLead' : tab === 'gruesse' ? 'xmas.greetingsLead' : 'xmas.calendarLead')))),
    h('nav', { class: 'xm-tabs', 'aria-label': t('xmas.title') }, TABS.map(([id, ico, key]) => h('a', { href: `#/weihnachten${id ? `/${id}` : ''}`, class: id === tab ? 'active' : '', 'aria-current': id === tab ? 'page' : null }, icon(ico, 16), h('span', {}, t(key))))),
    body);
  const cleanup = tab === 'geschenke' ? await gifts(body, query) : tab === 'gruesse' ? await greetings(body) : await calendar(body);
  clear(main, page);
  return cleanup;
}

// --- Advent calendar -----------------------------------------------------------------------------------------------------
/** What is behind a door. A question goes into the input field of the chat, nothing is sent. */
function showDoor(door) {
  const link = door.ask ? `#/chat?text=${encodeURIComponent(door.ask)}` : door.link;
  if (door.extra) winterSurprise(door.extra);
  modal({
    title: t('xmas.doorNr', { nr: door.nr }),
    body: h('div', { class: 'xm-tip' }, h('span', { class: 'xm-tip-ico' }, icon(doorIcon(door), 30)), h('h3', {}, door.title), h('p', {}, door.text),
      door.ask ? h('blockquote', {}, door.ask) : null),
    actions: [{ label: t('common.close') }, ...(link ? [{ label: t('xmas.tryIt'), kind: 'primary', run: () => { window.location.hash = link; } }] : [])],
  });
}

async function calendar(body) {
  let data = await get('/weihnachten/kalender');
  const count = h('p', { class: 'xm-count', role: 'status' });
  const grid = h('ol', { class: 'xm-grid' });
  const drawCount = () => { count.textContent = data.waiting ? tn('xmas.waiting', data.waiting) : data.opened === 24 ? t('xmas.allOpen') : t('xmas.upToDate'); };

  function door(d) {
    const label = d.opened ? t('xmas.doorOpen', { nr: d.nr, title: d.title }) : d.ready ? t('xmas.doorReady', { nr: d.nr }) : t('xmas.doorLocked', { nr: d.nr });
    const el = h('button', { type: 'button', class: `xm-door ${d.opened ? 'opened' : d.ready ? 'ready' : 'locked'} ${data.today === d.nr ? 'today' : ''}`, 'aria-label': label, dataset: { door: d.nr } },
      h('span', { class: 'xm-in', 'aria-hidden': 'true' }, d.opened ? [icon(doorIcon(d), 22), h('small', {}, d.title)] : null),
      h('span', { class: 'xm-front', 'aria-hidden': 'true' }, h('b', {}, String(d.nr)), h('i', {})));
    el.addEventListener('click', async () => {
      if (d.opened) { showDoor(d); return; }
      if (!d.ready) { toast(t('xmas.notYet', { nr: d.nr })); el.classList.remove('shake'); void el.offsetWidth; el.classList.add('shake'); return; }
      const fresh = await busy(el, () => post(`/weihnachten/kalender/${d.nr}`));
      if (!fresh) return;
      Object.assign(d, fresh);
      data.opened += 1; data.waiting -= 1; drawCount();
      clear(el.querySelector('.xm-in'), icon(doorIcon(d), 22), h('small', {}, d.title));
      el.classList.remove('ready'); el.classList.add('opened');
      el.setAttribute('aria-label', t('xmas.doorOpen', { nr: d.nr, title: d.title }));
      setTimeout(() => { if (el.isConnected) showDoor(d); }, window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : 520);
    });
    return h('li', { style: `order:${ORDER.indexOf(d.nr)}` }, el);  // screen readers and the keyboard get 1 to 24
  }
  const draw = () => { drawCount(); clear(grid, data.doors.map(door)); };
  draw();
  clear(body, h('section', { class: 'xm-scene' }, h('div', { class: 'xm-sky', 'aria-hidden': 'true' }), h('header', {}, h('h2', {}, t('xmas.year', { year: String(data.year) })), count), grid));
  // The page may stay open past midnight
  const refresh = async () => { if (document.hidden) return; try { const next = await get('/weihnachten/kalender'); if (next.last !== data.last || next.opened !== data.opened) { data = next; draw(); } } catch { /* next time */ } };
  document.addEventListener('visibilitychange', refresh);
  const timer = setInterval(refresh, 300000);
  return () => { clearInterval(timer); document.removeEventListener('visibilitychange', refresh); };
}

// --- Gift ideas ----------------------------------------------------------------------------------------------------------
const price = (idea) => (!idea.price_to ? '' : idea.price_from && idea.price_from !== idea.price_to ? t('xmas.priceSpan', { from: num(idea.price_from), to: num(idea.price_to) }) : t('xmas.priceAbout', { price: num(idea.price_to) }));

async function gifts(body, query) {
  let data = await get('/weihnachten/geschenke');
  if (!data.people.length) {
    clear(body, h('div', { class: 'empty glass' }, icon('gift', 30), h('h2', {}, t('xmas.nobody')), h('p', { class: 'muted' }, t('xmas.nobodyText')), h('a', { class: 'btn primary', href: '#/netz' }, icon('network', 16), t('xmas.toNet'))));
    return undefined;
  }
  const wanted = (query.get('k') || '').replace(/^k:/, '');
  const who = h('select', { id: 'xm-person' });
  const fillPeople = () => { const kept = who.value; clear(who, data.people.map((p) => h('option', { value: p.id }, p.name))); who.value = kept || (data.people.some((p) => p.id === wanted) ? wanted : data.people[0].id); };
  const budget = h('input', { type: 'text', inputmode: 'numeric', maxlength: 6, placeholder: t('xmas.budgetAny') });
  const occasion = h('select', {}, options(OCCASIONS, 'xmas.occasion'));
  const hint = h('input', { type: 'text', maxlength: 300, placeholder: t('xmas.giftHintExample') });
  const known = h('p', { class: 'xm-known muted' });
  const list = h('div', { class: 'xm-people' });
  const person = () => data.people.find((p) => p.id === who.value);

  const reload = async () => { data = await get('/weihnachten/geschenke'); fillPeople(); draw(); };
  const act = async (run) => { try { await run(); await reload(); } catch (error) { toast(error.message, 'error'); } };
  const change = (idea, status) => act(() => patch(`/weihnachten/geschenke/${idea.id}`, { status }));
  const remove = async (idea) => { if (await confirmDialog(t('xmas.deleteIdea'), idea.title)) act(() => del(`/weihnachten/geschenke/${idea.id}`)); };
  const menu = (idea) => actionSheet({ title: idea.title, actions: [
    ...STATUS.filter((s) => s !== idea.status).map((s) => ({ label: t(`xmas.mark.${s}`), icon: s === 'verschenkt' ? 'heart' : s === 'besorgt' ? 'check' : 'gift', run: () => change(idea, s) })),
    { label: t('common.delete'), icon: 'trash', danger: true, run: () => remove(idea) }] });

  function card(idea) {
    const el = h('article', { class: `xm-idea is-${idea.status}`, dataset: { idea: idea.id } },
      h('header', {}, h('h4', {}, idea.title), h('button', { class: 'icon-btn', type: 'button', 'aria-label': t('xmas.moreFor', { title: idea.title }), onClick: () => menu(idea) }, icon('more', 16))),
      idea.why ? h('p', {}, idea.why) : null,
      h('footer', {}, h('span', { class: 'chip' }, t(`xmas.status.${idea.status}`)), price(idea) ? h('span', { class: 'xm-price' }, price(idea)) : null,
        idea.privat ? h('span', { class: 'xm-lock', title: t('xmas.localOnly') }, icon('lock', 13)) : null),
      idea.facts.length ? h('details', {}, h('summary', {}, t('xmas.basedOn')), h('ul', {}, idea.facts.map((f) => h('li', {}, f)))) : null);
    onLongPress(el, () => menu(idea));
    return el;
  }
  function draw() {
    const p = person();
    known.textContent = p.facts ? tn('xmas.knownFacts', p.facts) : t('xmas.knownNothing', { name: p.name });
    const groups = data.people.map((x) => [x, data.ideas.filter((i) => i.node_id === x.id)]).filter(([, all]) => all.length).sort(([a], [b]) => (b.id === p.id) - (a.id === p.id));
    clear(list, groups.length ? groups.map(([x, all]) => h('section', { class: 'panel glass' }, h('h3', {}, icon('user', 16), x.name, h('small', {}, tn('xmas.ideas', all.length))), h('div', { class: 'xm-ideas' }, all.map(card))))
      : h('p', { class: 'muted xm-none' }, t('xmas.noIdeas')));
  }
  const go = h('button', { class: 'btn primary', type: 'submit' }, icon('spark', 16), t('xmas.suggest'));
  const own = h('button', { class: 'btn', type: 'button', onClick: async () => { const title = await promptDialog(t('xmas.ownIdeaFor', { name: person().name }), t('xmas.idea')); if (title?.trim()) act(() => post('/weihnachten/geschenke', { person: who.value, title, occasion: occasion.value })); } }, icon('plus', 16), t('xmas.ownIdea'));
  const form = h('form', { class: 'panel glass form xm-form', onSubmit: async (event) => {
    event.preventDefault();
    const result = await busy(go, () => post('/weihnachten/geschenke/vorschlagen', { person: who.value, budget: Number(budget.value.replace(/\D/g, '')) || 0, occasion: occasion.value, hint: hint.value }));
    if (!result) return;
    await reload();
    toast(result.left_out ? t('xmas.leftOut') : tn('xmas.newIdeas', result.added.length));
  } },
  h('div', { class: 'form-row three' }, field(t('xmas.forWhom'), who), field(t('xmas.occasionLabel'), occasion), field(t('xmas.budget'), budget)),
  field(t('xmas.giftHint'), hint), known, h('div', { class: 'xm-actions' }, go, own), h('small', { class: 'muted' }, t('xmas.priceNote')));
  who.addEventListener('change', draw);
  fillPeople(); draw();
  clear(body, form, list);
  return undefined;
}

// --- Greetings -----------------------------------------------------------------------------------------------------------
async function greetings(body) {
  let data = await get('/weihnachten/gruesse');
  const names = h('datalist', { id: 'xm-names' });
  const name = h('input', { type: 'text', maxlength: 80, list: 'xm-names', required: true, autocomplete: 'off' });
  const occasion = h('select', {}, options(OCCASIONS, 'xmas.occasion'));
  const tone = h('select', {}, options(TONES, 'xmas.tone'));
  const hint = h('input', { type: 'text', maxlength: 400, placeholder: t('xmas.greetingHintExample') });
  const text = h('textarea', { rows: 8, maxlength: data.max, placeholder: t('xmas.textEmpty') });
  const to = h('select', {});
  const later = h('input', { type: 'datetime-local' });
  const note = h('p', { class: 'muted xm-known' });
  const list = h('section', { class: 'panel glass', hidden: true });

  function drawTargets() {
    const kept = to.value;
    clear(names, [...new Set([...data.people, ...data.recipients.filter((r) => !r.me).map((r) => r.name)])].map((n) => h('option', { value: n })));
    clear(to, data.recipients.map((r) => h('option', { value: r.id }, r.me ? t('xmas.myChat') : r.name)));
    if (kept) to.value = kept;
    const usable = data.recipients.length > 0 && data.bot !== 'aus';
    send.disabled = !usable; to.disabled = !usable; later.disabled = !usable;
    note.textContent = data.bot === 'aus' ? t('xmas.noBot') : !data.recipients.length ? t('xmas.noRecipients') : data.recipients.find((r) => String(r.id) === to.value)?.me ? t('xmas.forwardNote') : t('xmas.senderNote');
  }
  const row = (g) => h('li', { class: `xm-sent is-${g.status}`, dataset: { greeting: g.id } },
    h('div', {}, h('strong', {}, g.me && g.name !== g.to ? t('xmas.forwardFor', { name: g.name }) : g.to), h('p', {}, g.content), h('small', { class: 'muted' }, `${t(`xmas.state.${g.status}`)} · ${when(g.sent_at || g.send_at)}`, g.error ? ` · ${g.error}` : '')),
    g.status === 'sendet' ? null : h('button', { class: 'icon-btn', type: 'button', title: t(g.status === 'geplant' ? 'xmas.stop' : 'common.delete'), 'aria-label': t(g.status === 'geplant' ? 'xmas.stop' : 'common.delete'),
      onClick: async () => { try { await del(`/weihnachten/gruesse/${g.id}`); await reload(); } catch (error) { toast(error.message, 'error'); } } }, icon(g.status === 'geplant' ? 'x' : 'trash', 15)));
  function drawList() {
    list.hidden = !data.greetings.length;
    clear(list, h('h3', {}, icon('list', 16), t('xmas.sentTitle')), h('ul', { class: 'xm-sent-list' }, data.greetings.map(row)));
  }
  const reload = async () => { data = await get('/weihnachten/gruesse'); drawTargets(); drawList(); };

  const write = h('button', { class: 'btn primary', type: 'submit' }, icon('spark', 16), t('xmas.write'));
  const form = h('form', { class: 'panel glass form', onSubmit: async (event) => {
    event.preventDefault();
    if (text.value.trim() && !(await confirmDialog(t('xmas.replaceTitle'), t('xmas.replaceText'), t('xmas.replace')))) return;
    const made = await busy(write, () => post('/weihnachten/gruesse/entwurf', { name: name.value, occasion: occasion.value, tone: tone.value, hint: hint.value }));
    if (!made) return;
    text.value = made.content;
    to.value = String(made.recipient ?? data.recipients.find((r) => r.me)?.id ?? to.value);
    drawTargets(); text.focus();
  } }, names, h('div', { class: 'form-row three' }, field(t('xmas.toWhom'), name), field(t('xmas.occasionLabel'), occasion), field(t('xmas.toneLabel'), tone)), field(t('xmas.greetingHint'), hint), h('div', { class: 'xm-actions' }, write));

  const send = h('button', { class: 'btn primary', type: 'button', onClick: async () => {
    if (!text.value.trim()) { toast(t('xmas.textMissing'), 'error'); text.focus(); return; }
    const target = data.recipients.find((r) => String(r.id) === to.value);
    const at = later.value ? new Date(later.value).getTime() / 1000 : null;
    const place = target.me ? t('xmas.myChat') : target.name;
    const sure = await new Promise((resolve) => { let ok = false; modal({ title: t('xmas.sureTitle'), onClose: () => resolve(ok), body: h('div', { class: 'xm-sure' }, h('p', { class: 'muted' }, at ? t('xmas.sureLater', { name: place, when: when(at) }) : t('xmas.sureNow', { name: place })), h('blockquote', {}, text.value.trim())),
      actions: [{ label: t('common.cancel') }, { label: t(at ? 'xmas.plan' : 'xmas.send'), kind: 'primary', run: () => { ok = true; } }] }); });
    if (!sure) return;
    const sent = await busy(send, () => post('/weihnachten/gruesse', { recipient: target.id, text: text.value, name: name.value || target.name, at }));
    if (!sent) return;
    await reload();
    if (sent.status === 'fehler') { toast(sent.error, 'error'); return; }
    text.value = ''; later.value = '';
    toast(t(sent.status === 'gesendet' ? 'xmas.sentToast' : 'xmas.plannedToast'));
  } }, icon('send', 16), t('xmas.send'));
  const copy = h('button', { class: 'btn', type: 'button', onClick: async () => { try { await navigator.clipboard.writeText(text.value); toast(t('xmas.copied')); } catch { toast(t('xmas.copyFailed'), 'error'); } } }, icon('copy', 16), t('xmas.copy'));
  const share = navigator.share ? h('button', { class: 'btn', type: 'button', onClick: () => navigator.share({ text: text.value }).catch(() => {}) }, icon('external', 16), t('xmas.share')) : null;
  later.addEventListener('change', () => clear(send, icon(later.value ? 'clock' : 'send', 16), t(later.value ? 'xmas.plan' : 'xmas.send')));
  to.addEventListener('change', drawTargets);
  drawTargets(); drawList();
  clear(body, form, h('section', { class: 'panel glass form' }, field(t('xmas.text'), text), h('div', { class: 'form-row' }, field(t('xmas.deliverTo'), to), field(t('xmas.sendAt'), later)), note, h('div', { class: 'xm-actions' }, send, copy, share)), list);
  const timer = setInterval(() => { if (!document.hidden && data.greetings.some((g) => ['geplant', 'sendet'].includes(g.status))) whenDropdownsClosed(() => reload().catch(() => {})); }, 20000);
  return () => clearInterval(timer);
}
