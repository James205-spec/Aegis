// Settings → Backup: encrypted backups to an external disk, the weekly restore test and restoring (aegis/sicherung.py).
// i18n: all texts from the catalog
import { get, post } from '../api.js';
import { t, tn } from '../i18n.js';
import { bytes, clear, dateTime, field, h, icon, modal, num, relTime, toast } from '../ui.js';

if (!document.getElementById('sicherung-css')) {
  document.head.append(h('link', { id: 'sicherung-css', rel: 'stylesheet', href: '/static/css/sicherung.css' }));
}

const STATES = {
  ok: ['ok', 'check'], neu: ['wait', 'clock'], laeuft: ['busy', 'refresh'], pausiert: ['wait', 'pause'], platte_fehlt: ['warn', 'alert'],
  fehler: ['warn', 'alert'], veraltet: ['warn', 'alert'], aus: ['wait', 'info'], unbekannt: ['wait', 'info'],
};
const size = (value) => (value >= 1024 ** 3 ? `${num(value / 1024 ** 3)} GB` : bytes(value));
const foot = (...buttons) => h('div', { class: 'backup-foot' }, buttons);
const facts = (...rows) => h('dl', { class: 'facts sync-facts' }, rows.filter(Boolean).flatMap(([label, value]) => [h('dt', {}, label), h('dd', {}, value)]));

function badge(state) {
  const [tone] = STATES[state] || STATES.aus;
  return h('span', { class: `update-badge ${tone === 'ok' ? 'ok' : tone === 'warn' ? 'warn' : ''}` }, t(`backup.state.${state}`));
}

function head(state, title, text) {
  const [tone, glyph] = STATES[state] || STATES.aus;
  return h('div', { class: 'sync-head' },
    h('span', { class: `sync-dot ${tone === 'busy' ? 'wait' : tone}` }, tone === 'busy' ? h('span', { class: 'spinner' }) : icon(glyph, 14)),
    h('div', {}, h('h3', {}, title, badge(state)), text ? h('p', { class: 'muted small' }, text) : null));
}

/** The backup code: shown exactly once, with the reason why it matters. */
function showCode(code, done) {
  const seen = h('input', { type: 'checkbox' });
  const finish = h('button', { class: 'btn primary', type: 'button', disabled: true }, t('common.done'));
  seen.addEventListener('change', () => { finish.disabled = !seen.checked; });
  const copy = h('button', { class: 'btn', type: 'button' }, icon('copy', 16), t('backup.copyCode'));
  copy.addEventListener('click', async () => {
    try { await navigator.clipboard.writeText(code); toast(t('backup.codeCopied')); } catch { toast(t('backup.copyFailed'), 'error'); }
  });
  const dialog = modal({
    title: t('backup.codeTitle'),
    body: h('div', { class: 'form backup-code-dialog' },
      h('p', {}, t('backup.codeWhy')),
      h('p', { class: 'backup-code' }, h('code', {}, code)),
      h('p', { class: 'note' }, icon('alert', 14), h('span', {}, t('backup.codeOnce'))),
      h('label', { class: 'backup-choice' }, seen, h('span', {}, t('backup.codeNoted'))), foot(copy, finish)),
    onClose: done,
  });
  finish.addEventListener('click', () => dialog.close());
}

function diskPicker(state, onPick, label) {
  const own = h('input', { type: 'text', autocomplete: 'off', spellcheck: 'false', placeholder: t('backup.pathPlaceholder') });
  const disks = (state.platten || []).filter((disk) => !disk.gleiche_platte);
  const go = async (path, button) => {
    button.disabled = true;
    try { await onPick(path); } catch (error) { toast(error.message, 'error'); button.disabled = false; }
  };
  const list = disks.length
    ? h('ul', { class: 'device-list backup-disks' }, disks.map((disk) => {
      const pick = h('button', { class: 'btn primary small', type: 'button' }, label);
      pick.addEventListener('click', () => go(disk.pfad, pick));
      return h('li', {}, icon('archive', 18),
        h('div', {}, h('strong', {}, disk.pfad),
          h('span', { class: 'muted small' }, t('backup.diskFree', { free: size(disk.frei), total: size(disk.gesamt) }), disk.beschreibbar ? '' : ` · ${t('backup.diskReadonly')}`)),
        pick);
    }))
    : h('p', { class: 'note' }, icon('info', 14), h('span', {}, t('backup.noDisk')));
  const manual = h('button', { class: 'btn', type: 'button' }, t('backup.useFolder'));
  manual.addEventListener('click', () => go(own.value, manual));
  return [list, h('details', { class: 'backup-more' }, h('summary', {}, t('backup.otherFolder')),
    h('div', { class: 'form' }, field(t('backup.folder'), own, t('backup.folderHelp')), h('div', { class: 'row' }, manual))),
  h('details', { class: 'backup-more' }, h('summary', {}, t('backup.piTitle')),
    h('p', { class: 'muted small' }, t('backup.piText')), h('pre', { class: 'backup-cmd' }, 'lsblk -f\nsudo ./deploy/install.sh --sicherung /dev/sda1'))];
}

function howPanel() {
  return h('section', { class: 'panel glass' }, h('h3', {}, t('backup.howTitle')),
    h('dl', { class: 'facts wide' }, ['what', 'when', 'keep', 'test', 'code', 'not'].flatMap((key) => [
      h('dt', {}, t(`backup.how.${key}`)), h('dd', {}, t(`backup.howText.${key}`))])));
}

function setupPanel(state, rerender) {
  return h('section', { class: 'panel glass backup-panel' },
    head('aus', t('backup.setupTitle'), t('backup.setupText')),
    diskPicker(state, async (path) => {
      const result = await post('/sicherung/einrichten', { ziel: path });
      showCode(result.code, rerender);
    }, t('backup.useDisk')));
}

function passwordDialog(title, text, label, run) {
  const password = h('input', { type: 'password', autocomplete: 'current-password' });
  const go = h('button', { class: 'btn primary', type: 'button' }, label);
  const error = h('p', { class: 'form-error', role: 'alert', hidden: true });
  const dialog = modal({ title, body: h('div', { class: 'form' }, h('p', {}, text), field(t('auth.password'), password), error, foot(go)) });
  const submit = async () => {
    go.disabled = true;
    error.hidden = true;
    try { await run(password.value); dialog.close(); } catch (err) { error.textContent = err.message; error.hidden = false; go.disabled = false; }
  };
  go.addEventListener('click', submit);
  password.addEventListener('keydown', (event) => { if (event.key === 'Enter') submit(); });
  password.focus();
}

function checkCodeDialog() {
  const input = h('input', { type: 'text', autocomplete: 'off', spellcheck: 'false', placeholder: 'XXXX-XXXX-XXXX-XXXX-XXXX' });
  const answer = h('p', { class: 'muted', role: 'status' });
  const go = h('button', { class: 'btn primary', type: 'button' }, t('backup.check'));
  modal({ title: t('backup.checkCode'), body: h('div', { class: 'form' }, h('p', {}, t('backup.checkCodeText')), field(t('backup.code'), input), answer, foot(go)) });
  go.addEventListener('click', async () => {
    go.disabled = true;
    try {
      const { passt } = await post('/sicherung/code/pruefen', { code: input.value });
      clear(answer, icon(passt ? 'check' : 'alert', 14), ` ${passt ? t('backup.codeFits') : t('backup.codeWrong')}`);
    } catch (error) { clear(answer, icon('alert', 14), ` ${error.message}`); }
    go.disabled = false;
  });
  input.focus();
}

const progress = (run) => h('div', { class: 'umzug-progress' },
  h('p', { class: 'muted small' }, h('span', { class: 'spinner' }), ` ${t(`backup.run.${run.art}`)} · ${t(`backup.step.${run.schritt}`)}`),
  h('div', { class: 'umzug-bar', role: 'progressbar', 'aria-valuenow': String(run.prozent), 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-label': t(`backup.run.${run.art}`) },
    h('i', { style: { width: `${run.prozent}%` } })));

function testLine(probe) {
  if (!probe) return t('backup.testNone');
  if (!probe.ok) return h('span', { class: 'backup-bad' }, icon('alert', 14), ` ${relTime(probe.am)}: ${probe.meldung}`);
  const z = probe.zahlen || {};
  return h('span', { title: dateTime(probe.am) }, icon('check', 14), ` ${t('backup.testOk', { when: relTime(probe.am) })} `,
    h('span', { class: 'muted small' }, t('backup.testNumbers', { users: num(z.users), kbs: num(z.knowledge_bases), docs: num(z.documents), chats: num(z.conversations) })));
}

function statePanel(state, rerender) {
  const remote = state.ort === 'server';
  const run = (art) => async (event) => {
    event.currentTarget.disabled = true;
    try { await post('/sicherung/start', { art }); } catch (error) { toast(error.message, 'error'); }
    rerender();
  };
  const busy = state.zustand === 'laeuft';
  const hour = h('select', { 'aria-label': t('backup.hour') }, Array.from({ length: 24 }, (_, n) => h('option', { value: String(n), selected: n === state.stunde ? true : null }, `${String(n).padStart(2, '0')}:00`)));
  const change = async (body) => { try { await post('/sicherung/einstellungen', body); toast(t('backup.saved')); } catch (error) { toast(error.message, 'error'); } rerender(); };
  hour.addEventListener('change', () => change({ stunde: Number(hour.value) }));
  const last = state.letzte;
  return h('section', { class: 'panel glass backup-panel' },
    head(state.zustand, remote ? t('backup.titleOf', { server: state.server }) : t('backup.title'), t(`backup.stateText.${state.zustand}`)),
    state.laeuft ? progress(state.laeuft) : null,
    facts(
      [t('backup.last'), last ? h('span', { title: dateTime(last.am) }, `${relTime(last.am)} · ${size(last.bytes)}`) : t('backup.none')],
      [t('backup.testLabel'), testLine(state.probe)],
      [t('backup.daily'), remote ? `${String(state.stunde).padStart(2, '0')}:00` : hour],
      [t('backup.disk'), h('span', {}, h('code', {}, state.ziel), state.platte ? h('span', { class: 'muted small' }, ` · ${t('backup.diskFree', { free: size(state.platte.frei), total: size(state.platte.gesamt) })}`) : null)]),
    state.fehler ? h('p', { class: 'form-error' }, icon('alert', 14), state.fehler) : null,
    h('div', { class: 'row' },
      h('button', { class: 'btn primary', type: 'button', disabled: busy ? true : null, onClick: run('sicherung') }, icon('archive', 16), t('backup.now')),
      h('button', { class: 'btn', type: 'button', disabled: busy || !last ? true : null, onClick: run('probe') }, icon('check', 16), t('backup.testNow')),
      remote ? null : h('button', { class: 'btn ghost', type: 'button', onClick: () => change({ an: !state.an }) }, icon(state.an ? 'pause' : 'play', 16), state.an ? t('backup.pause') : t('backup.resume'))));
}

function listPanel(state) {
  const items = state.sicherungen || [];
  if (!items.length) return null;
  const shown = items.slice(0, 8);
  return h('section', { class: 'panel glass' }, h('h3', {}, tn('backup.count', items.length)),
    h('ul', { class: 'device-list' }, shown.map((item) => h('li', {}, icon('archive', 18),
      h('div', {}, h('strong', {}, dateTime(item.am)), h('span', { class: 'muted small' }, `${size(item.bytes)} · Ægis ${item.version}`))))),
    items.length > shown.length ? h('p', { class: 'muted small' }, t('backup.older', { n: num(items.length - shown.length) })) : null);
}

function codePanel(state, rerender) {
  const renew = () => passwordDialog(t('backup.newCode'), t('backup.newCodeText'), t('backup.newCode'), async (passwort) => {
    const result = await post('/sicherung/code/neu', { passwort });
    setTimeout(() => showCode(result.code, rerender), 0);
  });
  return h('section', { class: 'panel glass' }, h('h3', {}, t('backup.code')), h('p', { class: 'muted' }, t('backup.codePanel')),
    h('div', { class: 'row' },
      h('button', { class: 'btn', type: 'button', onClick: checkCodeDialog }, icon('key', 16), t('backup.checkCode')),
      h('button', { class: 'btn ghost', type: 'button', onClick: renew }, t('backup.newCode'))),
    h('details', { class: 'backup-more' }, h('summary', {}, t('backup.otherDisk')),
      diskPicker(state, async (path) => { await post('/sicherung/einrichten', { ziel: path }); toast(t('backup.diskChanged')); rerender(); }, t('backup.useDisk'))));
}

/** Pick a backup, type the code, put it in place. ``first``: before the first account exists (no password needed). */
export function restoreForm({ first = false, onDone }) {
  const list = h('div', { class: 'backup-found', role: 'radiogroup', 'aria-label': t('backup.found') });
  const code = h('input', { type: 'text', autocomplete: 'off', spellcheck: 'false', placeholder: 'XXXX-XXXX-XXXX-XXXX-XXXX' });
  const password = h('input', { type: 'password', autocomplete: 'current-password' });
  const folder = h('input', { type: 'text', autocomplete: 'off', spellcheck: 'false', placeholder: t('backup.pathPlaceholder') });
  const error = h('p', { class: 'form-error', role: 'alert', hidden: true });
  const go = h('button', { class: 'btn primary', type: 'button', disabled: true }, icon('download', 16), t('backup.restore'));
  let chosen = '';
  const fail = (err) => { error.textContent = err.message; error.hidden = false; };
  const load = async (path = '') => {
    error.hidden = true;
    clear(list, h('p', { class: 'muted small' }, h('span', { class: 'spinner' }), ` ${t('backup.searching')}`));
    try {
      const { sicherungen } = await get(`/sicherung/gefunden${path ? `?ordner=${encodeURIComponent(path)}` : ''}`);
      chosen = sicherungen[0]?.ordner || '';
      go.disabled = !chosen;
      clear(list, sicherungen.length ? sicherungen.slice(0, 12).map((item, index) => {
        const radio = h('input', { type: 'radio', name: 'backup', value: item.ordner, checked: index === 0 ? true : null });
        radio.addEventListener('change', () => { chosen = item.ordner; });
        return h('label', { class: 'backup-choice' }, radio, h('span', {}, dateTime(item.am), h('span', { class: 'muted small' }, ` · ${item.geraet} · ${size(item.bytes)}`)));
      }) : h('p', { class: 'note' }, icon('info', 14), h('span', {}, t('backup.nothingFound'))));
    } catch (err) { clear(list); fail(err); }
  };
  go.addEventListener('click', async () => {
    error.hidden = true;
    go.disabled = true;
    const label = [...go.childNodes];
    clear(go, h('span', { class: 'spinner' }), ` ${t('backup.restoring')}`);
    try {
      const result = await post('/sicherung/wiederherstellen', { ordner: chosen, code: code.value, passwort: password.value });
      onDone(result);
    } catch (err) { fail(err); clear(go, label); go.disabled = false; }
  });
  const look = h('button', { class: 'btn small', type: 'button', onClick: () => load(folder.value) }, icon('search', 14), t('backup.search'));
  load();
  return h('div', { class: 'form backup-restore' },
    h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('backup.found')), list),
    first && !window.aegisDesktop ? null : h('details', { class: 'backup-more' }, h('summary', {}, t('backup.otherFolder')), h('div', { class: 'form' }, field(t('backup.folder'), folder), h('div', { class: 'row' }, look))),
    field(t('backup.code'), code, t('backup.codeHelp')),
    first ? null : field(t('backup.adminPassword'), password),
    error, h('div', { class: 'row' }, go));
}

function restorePanel() {
  const open = () => {
    const dialog = modal({ title: t('backup.restoreTitle'), body: h('div', {}, h('p', { class: 'note' }, icon('alert', 14), h('span', {}, t('backup.restoreWarn'))),
      restoreForm({ onDone: () => { dialog.close(); toast(t('backup.restored')); setTimeout(() => window.location.reload(), 1200); } })) });
  };
  return h('section', { class: 'panel glass' }, h('h3', {}, t('backup.restoreTitle')), h('p', { class: 'muted' }, t('backup.restoreText')),
    h('div', { class: 'row' }, h('button', { class: 'btn', type: 'button', onClick: open }, icon('download', 16), t('backup.restoreOpen'))));
}

export async function renderBackupTab(content) {
  const state = await get('/sicherung');
  const rerender = () => { if (content.isConnected) renderBackupTab(content).catch((error) => toast(error.message, 'error')); };
  const remote = state.ort === 'server';
  const parts = state.eingerichtet
    ? [statePanel(state, rerender), listPanel(state), remote ? null : codePanel(state, rerender), remote ? null : restorePanel(), howPanel()]
    : remote
      ? [h('section', { class: 'panel glass' }, head(state.zustand, t('backup.titleOf', { server: state.server }), state.erreichbar ? t('backup.setupOnServer') : state.meldung)), howPanel()]
      : [setupPanel(state, rerender), restorePanel(), howPanel()];
  clear(content, parts.filter(Boolean));
  if (state.zustand === 'laeuft') setTimeout(() => { if (!document.querySelector('.modal')) rerender(); else setTimeout(rerender, 3000); }, 1500);
}
