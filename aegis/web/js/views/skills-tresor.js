// Skills-Seite: Konnektoren, Geld (Wallets/Konto mit Geldsperre) und Tresor – Unterseiten von #/skills.
// Zugangsdaten gehen nur vom Formular zum Server und kommen nie zurück (nur „gespeichert …a1b2“). Schreiben, Rechte
// erweitern, Grenzen lockern und Sperren aufheben braucht den entsperrten Tresor (Anmeldepasswort, 15 Minuten).
// i18n: all texts from the catalog
import { ApiError, del, get, post, put } from '../api.js';
import { navigate } from '../app.js';
import { brandIcon } from '../brand-icons.js';
import { actionSheet, clear, confirmDialog, dateTime, field, h, icon, modal, relTime, toast } from '../ui.js';
import { locale, t } from '../i18n.js';

const euro = (value) => `${Number(value || 0).toLocaleString(locale(), { minimumFractionDigits: 2, maximumFractionDigits: 2 })} €`;
const short = (text) => (text && text.length > 14 ? `${text.slice(0, 6)}…${text.slice(-4)}` : text || '');
export const NETWORK_ICON = { base: 'base', ethereum: 'ethereum', arbitrum: 'arbitrum', optimism: 'optimism', polygon: 'polygon',
  sepolia: 'ethereum', 'base-sepolia': 'base', bunq: 'bunq', 'bunq-sandbox': 'bunq', solana: 'solana', 'solana-devnet': 'solana',
  kraken: 'kraken', binance: 'binance' };

/** Tresor entsperren: Passwort-Blatt. Liefert true, wenn entsperrt. */
export function unlockVault(reason = t('vault.zumAendernVonZugangsdaten')) {
  return new Promise((resolve) => {
    let done = false;
    const input = h('input', { type: 'password', autocomplete: 'current-password', placeholder: t('vault.anmeldepasswort'), name: 'tresor-passwort' });
    const go = async () => {
      try {
        await post('/tresor/entsperren', { password: input.value });
        done = true;
        toast(t('vault.tresorFuer15Minuten'));
        resolve(true);
        return true;
      } catch (error) { toast(error.message, 'error'); input.select(); return false; }
    };
    const dialog = modal({
      title: t('vault.tresorEntsperren'),
      body: h('div', { class: 'form tresor-unlock' },
        h('div', { class: 'tresor-lock-art' }, icon('lock', 30)),
        h('p', { class: 'muted' }, reason),
        field(t('vault.passwort'), input, t('vault.zugangsdatenBleibenAES256'))),
      onClose: () => { if (!done) resolve(false); },
      actions: [{ label: t('common.cancel') }, { label: t('vault.entsperren'), kind: 'primary', run: go }],
    });
    input.addEventListener('keydown', async (event) => { if (event.key === 'Enter' && await go()) dialog.close(); });
  });
}

/** Führt fn aus; meldet der Server „gesperrt“ (423), erst entsperren und noch einmal versuchen. */
export async function withVault(fn) {
  try { return await fn(); } catch (error) {
    if (!(error instanceof ApiError) || error.status !== 423) throw error;
    if (!await unlockVault(error.message)) return null;
    return fn();
  }
}

function toggle(label, checked, hint = '') {
  const input = h('input', { type: 'checkbox', checked });
  const row = h('label', { class: 'sk-toggle' }, h('span', { class: 'sk-toggle-text' }, h('strong', {}, label), hint ? h('small', {}, hint) : null),
    h('span', { class: 'switch' }, input, h('i')));
  return { row, input };
}

function statusPill(status, text) {
  const map = { ok: ['ok', t('vault.verbunden')], fehler: ['bad', t('vault.fehler')], gesetzt: ['mid', t('vault.gespeichert')], '': ['mid', t('vault.ungeprueft')] };
  const [cls, label] = map[status] || map[''];
  return h('span', { class: `sk-pill ${cls}`, title: text || '' }, h('i'), label);
}

// --- Konnektoren ------------------------------------------------------------------------------------------------
export async function renderConnector(main, ref, isNew) {
  const data = await get('/tresor');
  const page = h('div', { class: 'page sk-page' });
  const row = isNew ? null : data.connectors.find((c) => c.id === ref);
  const spec = data.catalog.find((c) => c.type === (row ? row.type : ref));
  if (!spec) { navigate('#/skills'); return; }
  const values = {};
  const forget = new Set();
  const config = row?.config || {};
  const stored = new Set(row?.secrets?.fields || []);
  const fields = spec.fields.map((f) => {
    let control;
    if (f.type === 'select') control = h('select', { name: f.key }, f.options.map(([v, l]) => h('option', { value: v, selected: (config[f.key] ?? f.default) === v }, l)));
    else if (f.type === 'textarea') control = h('textarea', { name: f.key, rows: 5, placeholder: f.placeholder || '' }, config[f.key] || '');
    else control = h('input', { name: f.key, type: f.secret ? 'password' : 'text', autocomplete: f.secret ? 'new-password' : 'off', spellcheck: 'false',
      autocapitalize: 'off', value: f.secret ? '' : (config[f.key] ?? f.default ?? ''),
      placeholder: f.secret && stored.has(f.key) ? t('vault.gespeichertLeerLassenBehalten', { v1: row.secrets.hint || '••••••' }) : (f.placeholder || '') });
    values[f.key] = control;
    const extra = f.secret && stored.has(f.key) && !f.required
      ? h('button', { type: 'button', class: 'btn small ghost', onClick: (e) => { forget.add(f.key); control.placeholder = t('vault.wirdBeimSpeichernGeloescht'); e.target.remove(); } }, t('vault.entfernen')) : null;
    return h('div', { class: `field ${f.secret ? 'sk-secret-field' : ''}` },
      h('span', { class: 'field-label' }, f.secret ? icon('lock', 13) : null, f.label, f.required ? '' : h('small', { class: 'muted' }, ' (optional)')),
      control, f.help ? h('span', { class: 'field-help' }, f.help) : null, extra);
  });
  const enabled = toggle(t('vault.aktiv'), row ? !!row.enabled : true);
  const everyone = toggle(t('vault.auchMitarbeiterDuerfenIhn'), row ? !!row.everyone : false, t('vault.sonstNurAdmins'));
  const telegram = toggle(t('vault.ueberTelegramNutzbar'), row ? !!row.telegram : true);
  const confirmW = toggle(t('vault.vorDemSendenNachfragen'), row ? !!row.confirm_writes : true, t('vault.gisFragtVorJeder'));
  const collect = () => ({ type: spec.type, name: name.value.trim() || spec.name, values: Object.fromEntries(Object.entries(values).map(([k, el]) => [k, el.value])),
    forget: [...forget], enabled: enabled.input.checked, everyone: everyone.input.checked, telegram: telegram.input.checked, confirm_writes: confirmW.input.checked });
  const name = h('input', { type: 'text', value: row?.name || spec.name, name: 'name' });
  const save = async () => {
    const saved = await withVault(() => (row ? put(`/tresor/konnektoren/${row.id}`, collect()) : post('/tresor/konnektoren', collect())));
    if (!saved) return;
    toast(`${saved.name} gespeichert.`);
    if (!row) { navigate(`#/skills/k/${saved.id}`); return; }
    renderConnector(main, saved.id, false);
  };
  const check = async (btn) => {
    btn.disabled = true;
    try { const result = await post(`/tresor/konnektoren/${row.id}/pruefen`); toast(result.text, result.status === 'fehler' ? 'error' : 'info'); renderConnector(main, row.id, false); } catch (error) { toast(error.message, 'error'); }
    btn.disabled = false;
  };
  const remove = async () => {
    if (!await confirmDialog(t('vault.konnektorEntfernen'), t('vault.undSeineZugangsdatenWerden', { name: row.name }))) return;
    if (await withVault(() => del(`/tresor/konnektoren/${row.id}`))) { toast(t('vault.entfernt')); navigate('#/skills?bereich=konnektoren'); }
  };
  clear(page,
    h('a', { class: 'back', href: '#/skills?bereich=konnektoren' }, icon('chevron', 14), t('vault.skills')),
    h('div', { class: 'page-head sk-hero-head' },
      h('div', { class: 'sk-brand-head' }, brandIcon(spec.icon, 64),
        h('div', {}, h('h1', {}, row ? row.name : t('vault.connectName', { name: spec.name })), h('p', { class: 'muted' }, spec.description),
          row ? h('div', { class: 'sk-head-meta' }, statusPill(row.status, row.status_text), row.checked_at ? h('span', { class: 'muted' }, t('vault.geprueft', { checked_at: relTime(row.checked_at) })) : null,
            row.last_used ? h('span', { class: 'muted' }, t('vault.lastUsed', { when: relTime(row.last_used) })) : null) : null))),
    row?.status === 'fehler' ? h('p', { class: 'note bad' }, icon('alert', 14), row.status_text) : null,
    h('div', { class: 'sk-two' },
      h('section', { class: 'panel glass sk-form-panel' },
        h('h2', {}, t('vault.zugang')),
        h('div', { class: 'form' }, field(t('vault.nameInGis'), name, t('vault.soHeisstDerKonnektor')), fields,
          spec.help_url ? h('a', { class: 'sk-help-link', href: spec.help_url, target: '_blank', rel: 'noopener' }, icon('external', 14), t('vault.woFindeIchDas')) : null),
        h('h2', {}, t('vault.rechte')),
        h('div', { class: 'sk-toggles' }, enabled.row, everyone.row, telegram.row, confirmW.row),
        h('div', { class: 'sk-actions' },
          h('button', { class: 'btn primary', type: 'button', onClick: save }, icon('check', 16), row ? t('common.save') : t('vault.verbinden')),
          row ? h('button', { class: 'btn', type: 'button', onClick: (e) => check(e.currentTarget) }, icon('refresh', 16), t('vault.verbindungPruefen')) : null,
          row ? h('button', { class: 'btn ghost danger', type: 'button', onClick: remove }, icon('trash', 16), t('vault.entfernen')) : null)),
      h('section', { class: 'panel glass sk-side-panel' },
        h('h2', {}, t('vault.wasGisDamitKann')),
        h('ul', { class: 'sk-action-list' }, spec.actions.map((a) => h('li', {},
          h('div', {}, h('strong', {}, a.label, a.write ? h('span', { class: 'sk-mini-tag' }, t('vault.writes')) : null), h('p', { class: 'muted' }, a.desc),
            h('code', {}, a.id)),
          row ? h('button', { class: 'btn small ghost', type: 'button', onClick: () => tryAction(row, a) }, icon('play', 14), t('vault.ausprobieren')) : null))),
        h('div', { class: 'sk-vault-note' }, icon('shield', 18), h('div', {}, h('strong', {}, t('vault.imTresor')),
          h('p', { class: 'muted' }, t('vault.zugangsdatenLiegenAES256')))))));
  clear(main, page);
}

function tryAction(row, action) {
  const inputs = Object.fromEntries(Object.entries(action.params).map(([k, p]) => [k, p.type === 'object'
    ? h('textarea', { rows: 3, class: 'sk-mono', placeholder: t('vault.schluesselWert') })
    : h('input', { type: p.type === 'integer' ? 'number' : 'text', placeholder: p.description })]));
  const out = h('pre', { class: 'skill-run-out' }, t('vault.werteEintragenUndAusfuehren'));
  modal({
    title: `${row.name}: ${action.label}`, wide: true,
    body: h('div', { class: 'form' }, action.write ? h('p', { class: 'note' }, icon('alert', 14), t('vault.dieseAktionSchreibtWirklich')) : null,
      Object.entries(action.params).map(([k, p]) => field(`${k}${p.required ? ' *' : ''}`, inputs[k], p.description)), out),
    actions: [{ label: t('common.close') }, { label: t('vault.ausfuehren'), kind: 'primary', run: async () => {
      const params = {};
      for (const [k, el] of Object.entries(inputs)) {
        if (!el.value.trim()) continue;
        try { params[k] = action.params[k].type === 'object' ? JSON.parse(el.value) : action.params[k].type === 'integer' ? Number(el.value) : el.value; } catch { toast(t('vault.keinGueltigesJSON', { k }), 'error'); return false; }
      }
      out.textContent = t('vault.laeuft');
      try { const result = await post(`/tresor/konnektoren/${row.id}/ausfuehren`, { action: action.id, params }); out.textContent = JSON.stringify(result.ergebnis, null, 2); out.className = 'skill-run-out ok'; } catch (error) { out.textContent = `✖ ${error.message}`; out.className = 'skill-run-out bad'; }
      return false;
    } }],
  });
}

// --- Geld --------------------------------------------------------------------------------------------------------
export function walletCard(w, { big = false } = {}) {
  const lim = w.usage.grenzen;
  const dayPct = Math.min(100, (w.usage.heute / lim.pro_tag) * 100);
  const monthPct = Math.min(100, (w.usage.monat / lim.pro_monat) * 100);
  return h(big ? 'div' : 'a', { class: `sk-wallet ${w.locked ? 'locked' : ''} ${w.enabled ? '' : 'off'} kind-${w.kind}`, href: big ? null : `#/skills/wallet/${w.id}` },
    h('div', { class: 'sk-wallet-top' }, brandIcon(NETWORK_ICON[w.network] || 'wallet', big ? 44 : 34),
      h('div', { class: 'sk-wallet-name' }, h('strong', {}, w.name), h('small', {}, `${w.kind_label}${w.network_name ? ` · ${w.network_name}` : ''}`)),
      w.locked ? h('span', { class: 'sk-pill bad' }, icon('lock', 12), t('vault.gesperrt')) : w.enabled ? h('span', { class: 'sk-pill ok' }, h('i'), w.test ? t('vault.testnetz') : t('vault.aktiv')) : h('span', { class: 'sk-pill mid' }, t('vault.aus'))),
    h('div', { class: 'sk-wallet-addr sk-mono' }, w.address ? (big ? w.address : short(w.address)) : '—'),
    w.can_pay ? h('div', { class: 'sk-meters' },
      h('div', { class: 'sk-meter' }, h('div', { class: 'sk-meter-label' }, h('span', {}, t('vault.heute')), h('span', {}, `${euro(w.usage.heute)} / ${euro(lim.pro_tag)}`)),
        h('div', { class: `sk-bar ${dayPct > 80 ? 'hot' : ''}` }, h('i', { style: { width: `${dayPct}%` } }))),
      h('div', { class: 'sk-meter' }, h('div', { class: 'sk-meter-label' }, h('span', {}, t('vault.monat')), h('span', {}, `${euro(w.usage.monat)} / ${euro(lim.pro_monat)}`)),
        h('div', { class: `sk-bar ${monthPct > 80 ? 'hot' : ''}` }, h('i', { style: { width: `${monthPct}%` } })))) : h('p', { class: 'muted small' }, t('vault.nurBeobachtenGisKann')),
    w.locked && w.lock_reason ? h('p', { class: 'sk-lock-reason' }, icon('alert', 13), w.lock_reason) : null);
}

function limitsForm(limits) {
  const num = (key, label, help, step = '0.01') => {
    const input = h('input', { type: 'number', min: 0, step, value: limits[key], inputmode: 'decimal', name: key });
    return { key, el: field(label, h('div', { class: 'sk-euro' }, input, step === '1' ? null : h('span', {}, '€')), help), input };
  };
  const items = [num('pro_zahlung', t('vault.jeZahlungHoechstens'), t('vault.groessereZahlungenLoesenDie')),
    num('pro_tag', t('vault.jeTagHoechstens')), num('pro_monat', t('vault.jeMonatHoechstens')),
    num('gesamt', t('vault.insgesamtHoechstens'), t('vault.0KeineGesamtgrenze')),
    num('freigabe_ab', t('vault.nachfragenAb'), t('vault.abDiesemBetragFragt')),
    num('pro_stunde_anzahl', t('vault.zahlungenJeStunde'), t('vault.mehrLoesenDieSperre'), '1')];
  const only = toggle(t('vault.nurAnErlaubteEmpfaenger'), !!limits.nur_empfaenger, t('vault.jedeAndereAdresseWird'));
  const people = h('textarea', { rows: 3, class: 'sk-mono', placeholder: t('vault.anna0x2c755c23Domainhoster') },
    (limits.empfaenger || []).map((e) => `${e.name}; ${e.adresse}`).join('\n'));
  const node = h('div', { class: 'sk-limits' }, h('div', { class: 'sk-limit-grid' }, items.map((i) => i.el)), only.row,
    field(t('vault.erlaubteEmpfaenger'), people, t('vault.eineZeileJeEmpfaenger')));
  const value = () => ({ ...Object.fromEntries(items.map((i) => [i.key, Number(i.input.value || 0)])), nur_empfaenger: only.input.checked,
    empfaenger: people.value.split('\n').map((l) => l.split(';')).filter((p) => p.join('').trim()).map((p) => (p.length > 1 ? { name: p[0].trim(), adresse: p.slice(1).join(';').trim() } : { name: '', adresse: p[0].trim() })) });
  return { node, value };
}

/** Import per Recovery Phrase (12/24 Wörter) oder privatem Schlüssel. Die Wörter gehen nur an den Server, der daraus
 *  den Schlüssel des gewählten Kontos ableitet – gespeichert wird nur dieser Schlüssel, nie die Wörter. */
function phraseImport(kind, key) {
  let mode = 'phrase';
  const words = h('textarea', { name: 'phrase', rows: 3, autocomplete: 'off', autocapitalize: 'off', spellcheck: 'false', autocorrect: 'off',
    class: 'sk-phrase-input', placeholder: t('vault.wort1Wort2Wort312') });
  const count = h('small', { class: 'sk-phrase-count muted' }, t('vault.0Woerter'));
  const pass = h('input', { type: 'password', name: 'passphrase', autocomplete: 'off', placeholder: t('vault.passphrasePlaceholder') });
  const account = h('input', { type: 'number', name: 'konto', min: 0, max: 999, step: 1, value: 0, inputmode: 'numeric' });
  const scheme = h('select', { name: 'ableitung' },
    [['phantom', t('vault.phantomSolflareBackpackStandard')], ['kurz', t('vault.trustWalletAeltereSolflare')], ['cli', t('vault.solanaKeygenOhnePfad')]]
      .map(([v, l]) => h('option', { value: v }, l)));
  const list = h('ul', { class: 'sk-phrase-accounts' });
  const n = () => (words.value.toLowerCase().match(/[a-z]+/g) || []).length;
  const pick = (row, li) => {
    account.value = row.konto; if (kind === 'solana') scheme.value = row.ableitung;
    list.querySelectorAll('li').forEach((x) => x.classList.toggle('active', x === li));
  };
  const show = async (btn) => {
    btn.disabled = true;
    try {
      const res = await withVault(() => post('/tresor/wallets/vorschau', { kind, phrase: words.value, passphrase: pass.value }));
      if (!res) return;
      clear(list, res.konten.map((row) => {
        const li = h('li', { role: 'button', tabindex: 0, class: row.konto === Number(account.value) && (kind !== 'solana' || row.ableitung === scheme.value) ? 'active' : '' },
          h('code', {}, short(row.adresse)), h('small', { class: 'muted' }, t('vault.konto', { v1: row.konto + 1, ableitung_name: row.ableitung_name })), h('i', { class: 'sk-pick-check' }, icon('check', 14)));
        li.addEventListener('click', () => pick(row, li));
        return li;
      }));
    } catch (error) { toast(error.message, 'error'); } finally { btn.disabled = false; }
  };
  words.addEventListener('input', () => {
    const k = n();
    count.textContent = `${k} ${k === 1 ? t('vault.wort') : t('vault.woerter')}${[12, 15, 18, 21, 24].includes(k) ? ' ✓' : ''}`;
    count.classList.toggle('ok', [12, 15, 18, 21, 24].includes(k));
    clear(list);
  });
  const phraseBox = h('div', { class: 'sk-phrase' },
    field(t('vault.recoveryPhrase'), h('div', {}, words, count), t('vault.gehtNurAnDen')),
    h('details', { class: 'sk-phrase-more' }, h('summary', {}, t('vault.kontoPasswortZusatzAbleitung')),
      h('div', { class: 'sk-limit-grid' },
        field(t('vault.kontoNrInDer'), account, t('vault.0ErstesKontoAccount')),
        kind === 'solana' ? field(t('vault.walletApp'), scheme) : null),
      field(t('vault.passwortZusatz25Wort'), pass, t('vault.nurWennDuBeim'))),
    h('div', { class: 'sk-actions' }, h('button', { type: 'button', class: 'btn small', onClick: (e) => show(e.currentTarget) }, icon('eye', 14), t('vault.adressenAnzeigen'))),
    list);
  const keyBox = field(t('vault.privaterSchluessel'), key, kind === 'solana' ? t('vault.solanaKeyHelp') : t('vault.0xMit64Hex'));
  keyBox.hidden = true;
  const seg = h('div', { class: 'segmented', role: 'radiogroup' }, [['phrase', t('vault.recoveryPhrase')], ['key', t('vault.privaterSchluessel')]].map(([v, l]) =>
    h('button', { type: 'button', class: v === mode ? 'active' : '', 'data-mode': v, onClick: (e) => {
      mode = v;
      seg.querySelectorAll('button').forEach((b) => b.classList.toggle('active', b === e.currentTarget));
      phraseBox.hidden = v !== 'phrase'; keyBox.hidden = v !== 'key';
    } }, l)));
  return {
    node: h('div', { class: 'sk-import' }, seg, phraseBox, keyBox),
    usesPhrase: () => mode === 'phrase',
    value: () => ({ phrase: words.value, passphrase: pass.value, konto: Number(account.value) || 0, ableitung: scheme.value }),
  };
}

export function newWallet(data, done) {
  const kinds = [
    { kind: 'evm', mode: 'neu', label: t('vault.neueKryptoWalletGis'), icon: 'gem' },
    { kind: 'evm', mode: 'import', label: t('vault.kryptoWalletImportierenRecovery'), icon: 'key' },
    { kind: 'solana', mode: 'neu', label: t('vault.neueSolanaWalletGis'), icon: 'gem' },
    { kind: 'solana', mode: 'import', label: t('vault.solanaWalletImportierenRecovery'), icon: 'key' },
    { kind: 'boerse', label: t('vault.boersenkontoKrakenOderBinance'), icon: 'trend' },
    { kind: 'bunq', label: t('vault.bankkontoBeiBunqEigenes'), icon: 'building' },
    { kind: 'beobachten', label: t('vault.adresseNurBeobachtenOhne'), icon: 'eye' },
  ];
  actionSheet({ title: t('vault.walletOderKontoFuer'), actions: kinds.map((k) => ({ label: k.label, icon: k.icon, run: () => walletForm(data, k, done) })) });
}

function walletForm(data, choice, done) {
  const name = h('input', { type: 'text', name: 'name', value: { bunq: t('vault.gisKonto'), solana: t('vault.gisSolana'), boerse: '' }[choice.kind] ?? t('vault.gisWallet') });
  const solNets = data.solana_networks || [];
  const evmOptions = data.networks.map((n) => h('option', { value: n.id, selected: n.id === 'base' }, `${n.name}${n.test ? '' : t('vault.undUSDC', { native: n.native })}`));
  const solOptions = solNets.map((n) => h('option', { value: n.id, selected: n.id === 'solana' }, `${n.name}${n.test ? '' : t('vault.solUSDCUndToken')}`));
  const network = h('select', { name: 'network' }, choice.kind === 'solana' ? solOptions : choice.kind === 'beobachten' ? [...evmOptions, ...solOptions] : evmOptions);
  const exchange = h('select', { name: 'exchange' }, (data.exchanges || []).map((x) => h('option', { value: x.id }, `${x.name} · ${x.quote}`)));
  const apiSecret = h('input', { type: 'password', name: 'api_secret', autocomplete: 'off' });
  const key = h('input', { type: 'password', name: 'private_key', autocomplete: 'off', placeholder: choice.kind === 'solana' ? t('vault.solanaKeyPlaceholder') : t('vault.0x64HexZeichen') });
  const address = h('input', { type: 'text', name: 'address', placeholder: '0x…', spellcheck: 'false' });
  const apiKey = h('input', { type: 'password', name: 'api_key', autocomplete: 'off' });
  const iban = h('input', { type: 'text', name: 'iban', placeholder: 'NL12 BUNQ 0123 4567 89' });
  const sandbox = toggle(t('vault.bunqSandboxTestgeld'), false);
  const tg = toggle(t('vault.auchUeberTelegram'), false, t('vault.zahlungenPerTelegramDie'));
  const limits = limitsForm(data.limits_default);
  const phrase = choice.mode === 'import' ? phraseImport(choice.kind, key) : null;
  const body = h('div', { class: 'form' },
    choice.kind === 'evm' && choice.mode === 'neu' ? h('p', { class: 'note' }, icon('shield', 14), t('vault.gisErzeugtEinenNeuen')) : null,
    choice.kind === 'solana' && choice.mode === 'neu' ? h('p', { class: 'note' }, icon('shield', 14), t('vault.gisErzeugtEineNeue')) : null,
    choice.kind === 'boerse' ? h('p', { class: 'note' }, icon('shield', 14), t('vault.legeBeiDerBoerse')) : null,
    choice.kind === 'bunq' ? h('p', { class: 'note' }, icon('building', 14), t('vault.inDerBunqApp')) : null,
    field(t('vault.name'), name),
    ['evm', 'beobachten'].includes(choice.kind) ? field(t('vault.netz'), network, t('vault.baseIstGuenstigGebuehren')) : null,
    choice.kind === 'solana' ? field(t('vault.netz'), network, t('vault.devnetTestgeldOhneWert')) : null,
    choice.kind === 'boerse' ? [field(t('vault.boerse'), exchange), field(t('vault.apiSchluessel'), apiKey), field(t('vault.apiGeheimnis'), apiSecret, t('vault.gehtNurAnDen2'))] : null,
    choice.mode === 'import' ? phrase.node : null,
    choice.kind === 'beobachten' ? field(t('vault.adresse'), address) : null,
    choice.kind === 'bunq' ? [field(t('vault.apiSchluessel'), apiKey), field(t('vault.ibanDesUnterkontos'), iban, t('vault.leerErstesKontoDes')), sandbox.row] : null,
    choice.kind !== 'beobachten' ? [h('h3', { class: 'sk-sub' }, icon('shield', 16), t('vault.geldsperre')), limits.node, tg.row] : null);
  modal({
    title: { evm: t('vault.kryptoWallet'), solana: t('vault.solanaWallet'), boerse: t('vault.boersenkonto'), bunq: t('vault.bankkontoBunq'), beobachten: t('vault.adresseBeobachten') }[choice.kind], wide: true, body,
    actions: [{ label: t('common.cancel') }, { label: t('vault.anlegen'), kind: 'primary', run: async () => {
      const payload = { kind: choice.kind, name: name.value, network: choice.kind === 'boerse' ? exchange.value : network.value, private_key: phrase?.usesPhrase() ? '' : key.value, ...(phrase?.usesPhrase() ? phrase.value() : {}), address: address.value, api_key: apiKey.value, api_secret: apiSecret.value,
        iban: iban.value, sandbox: sandbox.input.checked, telegram: tg.input.checked, limits: choice.kind === 'beobachten' ? undefined : limits.value() };
      const made = await withVault(() => post('/tresor/wallets', payload));
      if (!made) return false;
      toast(`${made.name} angelegt.`);
      done?.(made);
      return true;
    } }],
  });
}

export async function renderWallet(main, walletId) {
  const [w, data] = await Promise.all([get(`/tresor/wallets/${walletId}`), get('/tresor')]);
  const page = h('div', { class: 'page sk-page' });
  const balanceBox = h('div', { class: 'sk-balance' }, h('span', { class: 'muted' }, t('vault.kontostandWirdGeladen')));
  const limits = limitsForm(w.usage.grenzen);
  const enabled = toggle(t('vault.walletAktiv'), !!w.enabled, t('vault.ausGisKannSie'));
  const tg = toggle(t('vault.ueberTelegramNutzbar'), !!w.telegram);
  const reload = () => renderWallet(main, walletId);
  const saveLimits = async () => {
    const saved = await withVault(() => put(`/tresor/wallets/${w.id}`, { limits: limits.value(), enabled: enabled.input.checked, telegram: tg.input.checked }));
    if (saved) { toast(t('vault.gespeichert2')); reload(); }
  };
  const actions = h('div', { class: 'sk-actions' },
    w.locked
      ? h('button', { class: 'btn primary', type: 'button', onClick: async () => { if (await withVault(() => post(`/tresor/wallets/${w.id}/entsperren`))) { toast(t('vault.geldsperreAufgehoben')); reload(); } } }, icon('key', 16), t('vault.geldsperreAufheben'))
      : w.can_pay ? h('button', { class: 'btn danger', type: 'button', onClick: async () => { await post(`/tresor/wallets/${w.id}/sperren`); toast(t('vault.gesperrt2')); reload(); } }, icon('lock', 16), t('vault.jetztSperren')) : null,
    ['evm', 'solana'].includes(w.kind) ? h('button', { class: 'btn ghost', type: 'button', onClick: () => exportKey(w) }, icon('download', 16), t('vault.schluesselSichern')) : null,
    h('button', { class: 'btn ghost danger', type: 'button', onClick: async () => {
      if (!await confirmDialog(t('vault.walletEntfernen'), ['evm', 'solana'].includes(w.kind) ? t('vault.derSchluesselWirdGeloescht') : t('vault.derZugangWirdGeloescht'))) return;
      if (await withVault(() => del(`/tresor/wallets/${w.id}`))) { toast(t('vault.entfernt')); navigate('#/skills/geld'); }
    } }, icon('trash', 16), t('vault.entfernen')));
  const statusLabel = { ausgefuehrt: ['ok', t('vault.ausgefuehrt')], laeuft: ['mid', t('vault.laeuft2')], unklar: ['mid', t('vault.unklar')], abgelehnt: ['bad', t('vault.abgelehnt')], gesperrt: ['bad', t('vault.sperreAusgeloest')], fehler: ['bad', t('vault.fehler')] };
  clear(page,
    h('a', { class: 'back', href: '#/skills/geld' }, icon('chevron', 14), t('vault.geld')),
    h('div', { class: 'page-head' }, h('div', {}, h('h1', {}, w.name), h('p', { class: 'muted' }, `${w.kind_label}${w.network_name ? ` · ${w.network_name}` : ''}`))),
    data.notaus ? h('p', { class: 'note bad' }, icon('stop', 14), t('vault.derGeldNotausIst')) : null,
    h('div', { class: 'sk-two' },
      h('div', { class: 'sk-stack' },
        walletCard(w, { big: true }),
        h('section', { class: 'panel glass' }, h('h2', {}, t('vault.guthaben')), balanceBox,
          w.address && w.kind !== 'bunq' ? h('div', { class: 'sk-addr-row' }, h('code', { class: 'sk-mono' }, w.address),
            h('button', { class: 'btn small ghost', type: 'button', onClick: () => { navigator.clipboard?.writeText(w.address); toast(t('vault.adresseKopiert')); } }, icon('copy', 14), t('vault.kopieren')),
            w.explorer ? h('a', { class: 'btn small ghost', href: w.explorer, target: '_blank', rel: 'noopener' }, icon('external', 14), t('vault.imExplorer')) : null) : null,
          w.kind === 'solana' ? h('p', { class: 'muted small' }, t('vault.zumAufladenAnDiese', { v1: w.test ? t('vault.devnetSOLKostenlos') : 'SOL' })) : null,
          w.kind === 'evm' ? h('p', { class: 'muted small' }, t('vault.zumAufladenAnDiese2', { v1: w.network_name.includes('Test') ? t('vault.testgeld') : t('vault.oderUSDC', { currency: w.currency }), network_name: w.network_name })) : null),
        h('section', { class: 'panel glass' }, h('h2', {}, t('vault.verlauf')),
          w.verlauf.length ? h('ul', { class: 'sk-ledger' }, w.verlauf.map((e) => {
            const [cls, label] = statusLabel[e.status] || ['mid', e.status];
            return h('li', {}, h('div', {}, h('strong', {}, `${e.amount} ${e.asset}`), h('span', { class: 'muted' }, ` · ${euro(e.amount_eur)}`),
              h('p', { class: 'muted small' }, t('vault.anText', { ts: dateTime(e.ts), short: short(e.recipient), v3: e.purpose ? ` · ${e.purpose}` : '', v4: e.channel ? ` · ${e.channel}` : '' })),
              e.note ? h('p', { class: 'small sk-ledger-note' }, e.note) : null),
            h('span', { class: `sk-pill ${cls}` }, h('i'), label));
          })) : h('p', { class: 'muted' }, t('vault.nochKeineZahlungen')))),
      h('section', { class: 'panel glass sk-form-panel' },
        h('h2', {}, icon('shield', 18), t('vault.geldsperre')),
        h('p', { class: 'muted' }, t('vault.prueftJedeZahlungIm')),
        w.can_pay ? limits.node : null, enabled.row, w.can_pay ? tg.row : null,
        h('div', { class: 'sk-actions' }, h('button', { class: 'btn primary', type: 'button', onClick: saveLimits }, icon('check', 16), t('common.save'))),
        actions)));
  clear(main, page);
  get(`/tresor/wallets/${w.id}/kontostand`).then((b) => {
    if (b.fehler) { clear(balanceBox, h('p', { class: 'note bad' }, icon('alert', 14), b.fehler)); return; }
    clear(balanceBox, h('div', { class: 'sk-balance-total' }, euro(b.eur)),
      h('div', { class: 'sk-balance-items' }, b.posten.map((p) => h('span', { class: 'sk-chip' }, brandIcon(p.asset === 'USDC' ? 'usdc' : p.mint ? 'wallet' : NETWORK_ICON[w.network] || 'wallet', 18), `${Number(p.amount).toLocaleString(locale(), { maximumFractionDigits: 6 })} ${p.asset}`))));
  }).catch((error) => clear(balanceBox, h('p', { class: 'muted' }, error.message)));
}

function exportKey(w) {
  const input = h('input', { type: 'password', autocomplete: 'current-password', placeholder: t('vault.anmeldepasswort') });
  const out = h('div');
  modal({ title: t('vault.schluesselSichern'), body: h('div', { class: 'form' },
    h('p', { class: 'note bad' }, icon('alert', 14), t('vault.werDiesenSchluesselHat')),
    field(t('vault.passwortZurBestaetigung'), input), out),
  actions: [{ label: t('common.close') }, { label: t('vault.anzeigen'), kind: 'primary', run: async () => {
    const result = await withVault(() => post(`/tresor/wallets/${w.id}/schluessel`, { password: input.value }));
    if (result) clear(out, h('code', { class: 'sk-mono sk-key-out' }, result.private_key));
    return false;
  } }] });
}

export async function renderMoney(main) {
  const data = await get('/tresor');
  const page = h('div', { class: 'page sk-page' });
  const notaus = async () => {
    const on = !data.notaus;
    const result = await withVault(() => put('/tresor/notaus', { on }));
    if (result) { toast(on ? t('vault.notausAnAlleZahlungen') : t('vault.notausAus')); renderMoney(main); }
  };
  clear(page,
    h('a', { class: 'back', href: '#/skills' }, icon('chevron', 14), t('vault.skills')),
    h('div', { class: 'page-head' }, h('div', {}, h('h1', {}, t('vault.geld')), h('p', { class: 'muted' }, t('vault.gisEigeneWalletsUnd'))),
      h('button', { class: 'btn primary', type: 'button', onClick: () => newWallet(data, (w) => navigate(`#/skills/wallet/${w.id}`)) }, icon('plus', 16), t('vault.walletOderKonto'))),
    data.is_client ? h('p', { class: 'note' }, icon('info', 14), t('vault.diesesGeraetGleichtMit')) : null,
    h('button', { class: `sk-notaus ${data.notaus ? 'on' : ''}`, type: 'button', onClick: notaus },
      h('span', { class: 'sk-notaus-icon' }, icon('stop', 22)),
      h('span', {}, h('strong', {}, data.notaus ? t('vault.notausIstANAlle') : t('vault.geldNotaus')),
        h('small', {}, data.notaus ? t('vault.tippenZumAusschaltenPasswort') : t('vault.einTippSperrtSofort')))),
    data.wallets.length ? h('div', { class: 'sk-wallet-grid' }, data.wallets.map((w) => walletCard(w)))
      : h('div', { class: 'empty glass' }, brandIcon('wallet', 56), h('h2', {}, t('vault.nochKeineWallet')), h('p', { class: 'muted' }, t('vault.gibGisEinKleines'))));
  clear(main, page);
}

export async function renderVault(main) {
  const [items, data] = await Promise.all([get('/tresor/tresor'), get('/tresor')]);
  const page = h('div', { class: 'page sk-page' });
  const owners = Object.fromEntries([...data.connectors.map((c) => [`konnektor:${c.id}`, { icon: c.icon, href: `#/skills/k/${c.id}` }]),
    ...data.wallets.map((w) => [`wallet:${w.id}`, { icon: NETWORK_ICON[w.network] || 'wallet', href: `#/skills/wallet/${w.id}` }])]);
  const until = data.vault.unlocked_until;
  clear(page,
    h('a', { class: 'back', href: '#/skills' }, icon('chevron', 14), t('vault.skills')),
    h('div', { class: 'page-head' }, h('div', {}, h('h1', {}, t('vault.tresor')), h('p', { class: 'muted' }, t('vault.alleZugangsdatenVonKonnektoren'))),
      until ? h('button', { class: 'btn', type: 'button', onClick: async () => { await post('/tresor/sperren'); toast(t('vault.tresorGesperrt')); renderVault(main); } }, icon('lock', 16), t('vault.sperren'))
        : h('button', { class: 'btn primary', type: 'button', onClick: async () => { if (await unlockVault()) renderVault(main); } }, icon('key', 16), t('vault.entsperren'))),
    h('div', { class: 'sk-vault-facts' },
      [['lock', 'AES-256-GCM', t('vault.jederWertEinzelnVerschluesselt')],
        ['network', t('vault.aufAllenGeraeten'), t('vault.reistImAbgleichPi')],
        ['eye', t('vault.fuerDieKIUnsichtbar'), t('vault.keinWerkzeugGibtWerte')],
        ['key', until ? t('vault.entsperrtBis', { v1: new Date(until * 1000).toLocaleTimeString(locale(), { hour: '2-digit', minute: '2-digit' }) }) : t('vault.gesperrt'), t('vault.aendernNurMitDeinem')]]
        .map(([i, title, d]) => h('div', { class: 'sk-fact glass' }, icon(i, 20), h('strong', {}, title), h('p', { class: 'muted small' }, d)))),
    items.length ? h('ul', { class: 'sk-vault-list panel glass' }, items.map((s) => {
      const owner = owners[s.owner] || { icon: 'rest', href: null };
      return h('li', {}, brandIcon(owner.icon, 36),
        h('div', {}, h('strong', {}, s.name || s.owner), h('p', { class: 'muted small' }, `${s.fields.join(', ')}${s.hint ? ` · ${s.hint}` : ''}`)),
        h('div', { class: 'sk-vault-meta muted small' }, s.last_used ? t('vault.genutzt', { last_used: relTime(s.last_used), uses: s.uses }) : t('vault.nochNieGenutzt'), h('br'), t('vault.geaendert', { updated_at: relTime(s.updated_at) })),
        owner.href ? h('a', { class: 'btn small ghost', href: owner.href }, t('common.open')) : null);
    })) : h('div', { class: 'empty glass' }, icon('lock', 28), h('h2', {}, t('vault.derTresorIstLeer')), h('p', { class: 'muted' }, t('vault.verbindeEinenKonnektorOder'))));
  clear(main, page);
}
