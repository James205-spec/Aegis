// Administration: users, settings (API keys, models, Telegram), audit log.
// i18n: all texts from the catalog
import { get, patch, post, put } from '../api.js';
import { ROLE_LABELS, state } from '../app.js';
import { clear, dateTime, field, h, icon, initials, modal, relTime, toast } from '../ui.js';
import { renderServerTab, renderUpdatesTab } from './server.js';
import { renderBackupTab } from './sicherung.js';
import { keyRef, loadKeys, renderKeysTab } from './keys.js';
import { loadOwnRechner, renderKiRechnerTab } from './kirechner.js';
import { renderZugriffTab } from '../zugriff.js';
import { renderOverrideSection } from '../ueberschreibung.js';
import { renderSystemPromptTab } from '../systemprompt.js';
import { speaker, voiceStatus } from '../voice.js';
import { localVoicePanel } from './stimme.js';
import { locale, sourceText, t, tn } from '../i18n.js';

/**
 * Label and help text of a server setting in the chosen language. The server sends German texts; the catalog keys
 * setting.<key> and setting.<key>.help only apply while their German text matches, so a changed server text is shown
 * as sent instead of an outdated translation.
 */
export function settingSpec(spec) {
  if (!spec) return spec;
  const own = (key, text) => (text && sourceText(key) === text ? t(key) : text);
  return { ...spec, label: own(`setting.${spec.key}`, spec.label), help: own(`setting.${spec.key}.help`, spec.help) };
}

// --- Benutzer -------------------------------------------------------------------
export async function renderUsers(main) {
  const page = h('div', { class: 'page' });
  clear(main, page);

  function userForm(user, reload) {
    const name = h('input', { type: 'text', value: user?.name || '', required: true });
    const email = h('input', { type: 'email', value: user?.email || '', required: true });
    const department = h('input', { type: 'text', value: user?.department || '', placeholder: t('admin.departmentExample') });
    const role = h('select', {}, Object.entries(ROLE_LABELS).map(([id, label]) => h('option', { value: id, selected: id === (user?.role || 'mitarbeiter') }, label)));
    const password = h('input', { type: 'password', autocomplete: 'new-password', placeholder: user ? t('admin.leerLassenUmEs') : t('admin.mindestens10Zeichen') });
    const active = h('input', { type: 'checkbox', checked: user ? user.active : true });
    modal({
      title: user ? t('admin.kontoBearbeiten') : t('admin.neuesKonto'),
      body: h('div', { class: 'form' }, field(t('admin.name'), name), field(t('admin.eMailAdresse'), email),
        h('div', { class: 'form-row' }, field(t('admin.rolle'), role), field(t('admin.abteilung'), department)),
        field(user ? t('admin.neuesPasswort') : t('admin.startpasswort'), password, t('admin.wirdAusschliesslichAlsArgon2id')),
        user ? h('label', { class: 'check-row' }, active, h('span', {}, h('strong', {}, t('admin.kontoAktiv')), h('small', {}, t('admin.deaktivierteKontenKoennenSich')))) : null,
        h('div', { class: 'role-help' },
          h('p', {}, h('strong', {}, t('admin.roleAdmin')), t('admin.roleAdminHelp')),
          h('p', {}, h('strong', {}, t('admin.roleManager')), t('admin.siehtUndSteuertAlle')),
          h('p', {}, h('strong', {}, t('admin.roleEmployee')), t('admin.roleEmployeeHelp')))),
      actions: [{ label: t('common.cancel') }, {
        label: user ? t('common.save') : t('admin.kontoAnlegen'), kind: 'primary',
        run: async () => {
          const body = { name: name.value, email: email.value, role: role.value, department: department.value };
          if (password.value) body.password = password.value;
          if (user) await patch(`/users/${user.id}`, { ...body, active: active.checked });
          else await post('/users', body);
          toast(user ? t('admin.kontoGespeichert') : t('admin.kontoAngelegt'));
          reload();
        },
      }],
    });
  }

  const draw = async () => {
    const users = await get('/users');
    clear(page,
      h('header', { class: 'page-head' },
        h('div', {}, h('h1', {}, t('admin.benutzer')), h('p', { class: 'muted' }, tn('admin.activeAccounts', users.filter((u) => u.active).length))),
        h('button', { class: 'btn primary', type: 'button', onClick: () => userForm(null, draw) }, icon('plus', 16), t('admin.neuesKonto'))),
      h('section', { class: 'panel glass' }, h('div', { class: 'table-wrap' }, h('table', { class: 'data' },
        h('thead', {}, h('tr', {}, h('th', {}, t('admin.name')), h('th', {}, t('admin.rolle')), h('th', {}, t('admin.abteilung')), h('th', {}, t('admin.telegram')), h('th', {}, t('admin.letzteAnmeldung')), h('th', {}))),
        h('tbody', {}, users.map((user) => h('tr', { class: user.active ? '' : 'inactive' },
          h('td', {}, h('div', { class: 'user-cell' }, h('span', { class: 'avatar' }, initials(user.name)),
            h('div', {}, h('strong', {}, user.name, user.id === state.user.id ? h('span', { class: 'muted' }, t('admin.sie')) : null), h('small', { class: 'muted' }, user.email)))),
          h('td', {}, h('span', { class: `badge role-${user.role}` }, ROLE_LABELS[user.role]), user.active ? null : h('span', { class: 'badge failed' }, t('admin.deaktiviert'))),
          h('td', {}, user.department || '–'),
          h('td', {}, user.telegram_linked ? h('span', { class: 'badge ok' }, icon('telegram', 12), user.telegram_username ? `@${user.telegram_username}` : t('admin.verknuepft')) : h('span', { class: 'muted' }, '–')),
          h('td', {}, user.last_login_at ? relTime(user.last_login_at) : t('admin.nochNie')),
          h('td', { class: 'actions' }, h('button', { class: 'icon-btn', type: 'button', title: t('admin.bearbeiten'), onClick: () => userForm(user, draw) }, icon('edit', 16))))))))));
  };
  await draw();
}

// --- Einstellungen ----------------------------------------------------------------
// Seitennavigation: nach Themen gruppiert statt zwölf Reiter in einer Zeile.
const NAV = () => [
  [t('admin.zugaenge'), [['schluessel', t('admin.schluesselZugaenge'), 'key'], ['zugriff', t('admin.desktopZugriff'), 'monitor']]],
  [t('admin.ki'), [['ki', t('admin.modelleAnbieter'), 'cpu'], ['systemprompt', t('admin.systemprompt'), 'code'], ['kirechner', t('admin.kiRechner'), 'server'], ['sprache', t('admin.sprache'), 'mic'], ['wissen', t('admin.wissenOcr'), 'book']]],
  [t('admin.bereiche'), [['web', t('admin.websuche'), 'globe'], ['osint', t('admin.rechercheOsint'), 'radar'], ['whatsapp', t('admin.whatsapp'), 'bubbles'], ['aufnahmen', t('nav.aufnahmen'), 'mic'], ['radar', t('admin.kiRadar'), 'pulse']]],
  [t('admin.kanaele'), [['telegram', t('admin.telegram'), 'telegram'], ['email', t('admin.eMail'), 'mail']]],
  [t('admin.system'), [['allgemein', t('admin.allgemein'), 'settings'], ['server', t('admin.serverAbgleich'), 'server'], ['sicherung', t('backup.title'), 'archive'], ['updates', t('admin.updates'), 'refresh'], ['sicherheit', t('admin.sicherheit'), 'shield']]],
];
const TABS = () => NAV().flatMap(([, tabs]) => tabs);
const TAB_INTRO = () => ({
  schluessel: t('admin.alleApiSchluesselAn'),
  zugriff: t('admin.gisBedientBeiBedarf'),
  ki: t('admin.welchesModellGisStandardmaessig'),
  systemprompt: t('admin.allesWasGisEinem'),
  kirechner: t('admin.dieserPcRechnetMit'),
  sprache: t('admin.zuhoerenDenkenUndSprechen'),
  wissen: t('admin.vektorisierungUndTexterkennungFuer'),
  web: t('admin.suchdienstFuerAktuelleInformationen'),
  osint: t('admin.rechercheInOeffentlichenQuellen'),
  whatsapp: t('admin.whatsappAgentMedienKi'),
  radar: t('admin.wasDasKiRadar'),
  telegram: t('admin.gisImTelegramChat'),
  email: t('admin.eMailsVomMac'),
  aufnahmen: t('rec.settingsIntro'),
  allgemein: t('admin.firmennameAdresseUndMitteilungen'),
  server: t('admin.umzugAufDenPi'),
  sicherung: t('backup.intro'),
  updates: t('admin.derPiHoltSich'),
  sicherheit: t('admin.wieGisDatenSchluessel'),
});
const PROVIDERS = () => [
  ['mistral', t('admin.mistralAi'), t('admin.empfohlenerStandardChatEmbeddings')],
  ['openai', t('admin.openai'), t('admin.gptModelleUndEmbeddings')],
  ['anthropic', t('admin.anthropic'), t('admin.claudeModelleFuerDen')],
  ['custom', t('admin.eigenerAnbieter'), t('admin.jederOpenaiKompatibleEndpunkt')],
];
const OPTION_LABELS = (key) => ({ chat: t('admin.wieImChatGewaehlt'), mistral: t('admin.mistralAi'), openai: t('admin.openai'), anthropic: t('admin.anthropicClaude'), custom: t('admin.eigenerAnbieter'), demo: t('admin.demoModusOhneSprachmodell'), lokal: t('admin.lokalOfflineEinfacheQualitaet'), auto: t('admin.automatischNurScans'), immer: t('admin.immer'), aus: t('admin.aus'), an: t('admin.optOn'), standard: t('admin.optStandard'), fragen: t('admin.optAsk'), api: t('admin.optApi'), ausblenden: t('admin.optHide'),
  normal: t('admin.normalEigentuemerBeteiligteGleiche'), gruendlich: t('admin.gruendlichZweiEbenenMehr'),
  duckduckgo: t('admin.duckduckgoOhneSchluessel'), brave: t('admin.braveSearchApiKey'), tavily: t('admin.tavilyApiKey'), searxng: t('admin.searxngEigenerServer'),
  google: t('admin.googlePublicDns'), cloudflare: t('admin.cloudflare111'), admin: t('admin.nurAdministratoren'), 'admin,manager': t('admin.administratorenUndTeamleitungen'),
  'admin,manager,mitarbeiter': t('admin.alleMitarbeitenden'),
  ...(key === 'tts_provider' ? { lokal: t('voiceLocal.option') } : {}),
  ...(key === 'citation_check' ? { auto: t('admin.citeAuto'), regeln: t('admin.citeRules'), genau: t('admin.citeClose') } : {}) });

export async function renderSettings(main, query) {
  const page = h('div', { class: 'page settings-page' });
  clear(main, page);
  const OLD_TABS = { 'ki-anbieter': 'ki' };
  const wanted = OLD_TABS[query?.get('tab')] || query?.get('tab');
  let tab = TABS().some(([id]) => id === wanted) ? wanted : 'schluessel';
  let data;
  let keys;
  let ownRechner = { available: false };
  const shown = (id) => id !== 'kirechner' || ownRechner.available;
  const dirty = {};
  const keysCtx = { focus: query?.get('key') || null, dirty, control: (key, onChange) => control(key, onChange) };
  const keyItem = (key) => keys?.items.find((i) => i.key === key);
  const openKey = (key) => { tab = 'schluessel'; keysCtx.focus = key; history.replaceState(null, '', `#/einstellungen?tab=schluessel&key=${key}`); draw(); };
  /** Instead of an input field: the key's status with a jump to "Keys & access". */
  const keyLink = (key) => keyRef(keyItem(key), openKey);

  const item = (key) => data.items.find((i) => i.key === key);

  function control(key, onChange) {
    const spec = settingSpec(item(key));
    const mark = onChange || ((value) => { dirty[key] = value; saveBar.hidden = false; });
    let input;
    if (spec.kind === 'bool') {
      input = h('label', { class: 'switch' }, h('input', { type: 'checkbox', checked: (dirty[key] ?? spec.value) === '1' || dirty[key] === true, onChange: (e) => mark(e.target.checked) }), h('i'));
      return h('div', { class: 'field switch-field' }, h('div', {}, h('span', { class: 'field-label' }, spec.label), spec.help ? h('span', { class: 'field-help' }, spec.help) : null), input);
    }
    if (spec.kind === 'select') {
      input = h('select', { onChange: (e) => { mark(e.target.value); if (key === 'search_provider' && !onChange) draw(); } }, spec.options.map((o) => h('option', { value: o, selected: o === (dirty[key] ?? spec.value) }, OPTION_LABELS(key)[o] || o)));
    } else if (spec.kind === 'textarea') {
      input = h('textarea', { rows: 4, onInput: (e) => mark(e.target.value) }, dirty[key] ?? spec.value);
    } else if (spec.secret) {
      input = h('div', { class: 'secret' },
        h('input', { type: 'password', autocomplete: 'off', placeholder: spec.is_set ? t('admin.storedHint', { hint: spec.hint }) : t('admin.nochNichtHinterlegt'), value: dirty[key] || '', onInput: (e) => { if (e.target.value) mark(e.target.value); else delete dirty[key]; } }),
        spec.is_set ? h('button', { class: 'btn', type: 'button', title: t('admin.gespeichertenWertEntfernen'), onClick: () => { mark(''); toast(t('admin.wirdBeimSpeichernEntfernt')); } }, icon('trash', 14)) : null);
      return field(spec.label, input, spec.is_set ? t('admin.verschluesseltGespeichertDerWert') : t('admin.wirdMitAes256'));
    } else {
      input = h('input', { type: spec.kind === 'int' || spec.kind === 'float' ? 'text' : 'text', inputmode: spec.kind === 'int' ? 'numeric' : null, value: dirty[key] ?? spec.value, onInput: (e) => mark(e.target.value) });
    }
    return field(spec.label, input, spec.help);
  }

  /** Model name with a test button: sends a tiny request to exactly this model and shows the provider's answer. */
  function modelControl(key, kind = 'text') {
    const out = h('span', { class: 'result' });
    const tips = h('span', { class: 'row' });
    const box = control(key);
    const input = box.querySelector('input');
    const button = h('button', { class: 'btn small', type: 'button' }, icon('bolt', 13), t('admin.modellPruefen'));
    button.addEventListener('click', async () => {
      button.disabled = true;
      out.className = 'result'; clear(out, h('span', { class: 'spinner' }), t('admin.anfrageLaeuft')); clear(tips);
      try {
        const res = await post('/settings/test-model', { model: input.value.trim(), kind, setting: key });
        out.className = `result ${res.ok ? 'ok' : 'bad'}`;
        clear(out, icon(res.ok ? 'check' : 'alert', 14), res.message);
        clear(tips, (res.suggestions || []).length ? h('span', { class: 'muted small' }, t('admin.ihrZugangKennt')) : null,
          (res.suggestions || []).map((name) => h('button', { type: 'button', class: 'chip-btn', title: t('admin.uebernehmen'),
            onClick: () => { const value = res.provider && input.value.includes(':') ? `${res.provider}:${name}` : name; input.value = value; input.dispatchEvent(new Event('input')); clear(tips); clear(out); } }, name)));
      } catch (error) { out.className = 'result bad'; clear(out, icon('alert', 14), error.message); }
      button.disabled = false;
    });
    return h('div', { class: 'form' }, box, h('div', { class: 'model-check' }, button, out, tips));
  }

  const saveBar = h('div', { class: 'save-bar glass', hidden: true },
    h('span', {}, t('admin.ungespeicherteAenderungen')),
    h('button', { class: 'btn', type: 'button', onClick: () => { Object.keys(dirty).forEach((k) => delete dirty[k]); saveBar.hidden = true; draw(); } }, t('admin.verwerfen')),
    h('button', {
      class: 'btn primary', type: 'button',
      onClick: async () => {
        try {
          const saved = await put('/settings', dirty);
          Object.keys(dirty).forEach((k) => delete dirty[k]);
          saveBar.hidden = true;
          toast(t('admin.einstellungenGespeichert'));
          (saved?.warnings || []).forEach((text) => toast(text, 'error'));
          await load();
        } catch (error) { toast(error.message, 'error'); }
      },
    }, t('common.save')));

  function providerCard([id, label, text]) {
    const result = h('div', { class: 'test-result' });
    const isDefault = (dirty.llm_provider ?? item('llm_provider').value) === id;
    const configured = ['ok', 'gesetzt'].includes(keyItem(`${id}_api_key`)?.state);
    return h('section', { class: `panel glass provider ${isDefault ? 'default' : ''}` },
      h('header', {}, h('div', {}, h('h3', {}, label, isDefault ? h('span', { class: 'badge ok' }, t('admin.standard')) : null,
        configured ? h('span', { class: 'badge' }, icon('check', 12), t('admin.eingerichtet')) : null), h('p', { class: 'muted' }, text)),
      h('button', {
        class: 'btn', type: 'button',
        onClick: async () => {
          if (Object.keys(dirty).length) { toast(t('admin.bitteZuerstSpeichern')); return; }
          clear(result, h('span', { class: 'spinner' }), t('admin.verbindungWirdGeprueft'));
          const res = await post('/settings/test-provider', { provider: id });
          clear(result, h('p', { class: res.ok ? 'ok-line' : 'form-error' }, icon(res.ok ? 'check' : 'alert', 14), res.message),
            res.models.length ? h('details', {}, h('summary', {}, t('admin.verfuegbareModelleAnzeigen')), h('div', { class: 'tag-cloud' }, res.models.map((m) => h('span', { class: 'tag' }, m)))) : null);
        },
      }, t('admin.verbindungTesten'))),
      h('div', { class: 'form' },
        keyLink(`${id}_api_key`), control(`${id}_models`)),
      result);
  }

  function draw() {
    const content = h('div', { class: 'settings-content' });
    if (tab === 'schluessel') {
      keysCtx.keys = keys;
      renderKeysTab(content, keysCtx);
    } else if (tab === 'ki') {
      content.append(
        h('section', { class: 'panel glass' }, h('h3', {}, t('admin.standardFuerAlleMitarbeitenden')),
          h('div', { class: 'form' }, h('div', { class: 'form-row' }, control('llm_provider'), control('llm_model')),
            h('div', { class: 'form-row' }, control('telegram_model')),
            h('div', { class: 'form-row' }, control('temperature'), control('agent_max_steps')),
            control('agent_instructions'), control('context_windows'))),
        ...PROVIDERS().map(providerCard));
    } else if (tab === 'systemprompt') {
      renderSystemPromptTab(content).catch((error) => content.append(h('p', { class: 'form-error' }, error.message)));
    } else if (tab === 'zugriff') {
      renderZugriffTab(content, { control }).catch((error) => content.append(h('p', { class: 'form-error' }, error.message)));
    } else if (tab === 'kirechner') {
      renderKiRechnerTab(content, ownRechner).catch((error) => content.append(h('p', { class: 'form-error' }, error.message)));
    } else if (tab === 'wissen') {
      content.append(h('section', { class: 'panel glass' }, h('h3', {}, t('admin.vektorisierung')),
        h('p', { class: 'muted' }, t('admin.neueWissensdatenbankenVerwendenDieses')),
        h('div', { class: 'form' }, h('div', { class: 'form-row' }, control('embed_provider'), control('embed_model')), control('search_top_k'), control('local_rerank_model'), control('citation_check'))),
      h('section', { class: 'panel glass' }, h('h3', {}, t('admin.texterkennungOcr')),
        h('p', { class: 'muted' }, t('admin.gescanntePdfsUndBilder')),
        h('div', { class: 'form' }, h('div', { class: 'form-row' }, control('ocr_mode'), control('ocr_model')))));
    } else if (tab === 'web') {
      const provider = dirty.search_provider ?? item('search_provider').value;
      content.append(h('section', { class: 'panel glass' }, h('h3', {}, t('admin.websuche')),
        h('p', { class: 'muted' }, t('admin.mitDerWebsucheFindet')),
        h('div', { class: 'form' }, control('search_provider'),
          provider === 'brave' || provider === 'tavily' ? keyLink('search_api_key') : null,
          provider === 'searxng' ? control('search_base_url') : null),
        h('p', { class: 'note' }, icon('shield', 14), provider === 'aus'
          ? t('admin.dieWebsucheIstAusgeschaltet')
          : provider === 'searxng' ? t('admin.suchanfragenGehenAusschliesslichAn')
            : t('admin.suchanfragenVerlassenIhrNetz'))));
    } else if (tab === 'osint') {
      const sourcesBox = h('div', { class: 'source-switches' }, h('span', { class: 'spinner' }));
      const listsBox = h('div', {}, h('span', { class: 'spinner' }));
      const drawLists = (lists) => clear(listsBox, h('div', { class: 'table-wrap' }, h('table', { class: 'data compact' },
        h('thead', {}, h('tr', {}, h('th', {}, t('admin.liste')), h('th', { class: 'n' }, t('admin.eintraege')), h('th', {}, t('admin.zuletztGeladen')), h('th', {}, t('admin.hinweis')))),
        h('tbody', {}, lists.map((list) => h('tr', {},
          h('td', {}, h('strong', {}, list.name)), h('td', { class: 'n' }, list.entries ? list.entries.toLocaleString(locale()) : '–'),
          h('td', {}, list.fetched_at ? relTime(list.fetched_at) : h('span', { class: 'badge failed' }, t('admin.listNever'))),
          h('td', { class: 'small' }, list.error ? h('span', { class: 'form-error' }, list.error) : '–')))))));
      get('/osint/sanctions').then(drawLists).catch((error) => clear(listsBox, h('p', { class: 'form-error' }, error.message)));
      const drawSources = (sources) => {
        const groups = {};
        sources.forEach((source) => { (groups[source.group] ||= []).push(source); });
        clear(sourcesBox, Object.entries(groups).map(([group, items]) => [h('h4', { class: 'sub-head' }, group), items.map((source) => h('div', { class: 'field switch-field' },
          h('div', {}, h('span', { class: 'field-label' }, source.name, source.needs_key && !source.key_set ? h('span', { class: 'badge' }, t('admin.schluesselFehlt')) : null),
            h('span', { class: 'field-help' }, t('admin.sourceHelp', { purpose: source.purpose, sends: source.sends }))),
          h('label', { class: 'switch' }, h('input', {
            type: 'checkbox', checked: source.switched_on,
            onChange: async () => {
              const disabled = [...sourcesBox.querySelectorAll('input[data-source]')].filter((el) => !el.checked).map((el) => el.dataset.source);
              try { drawSources(await put('/osint/sources', { disabled })); toast(t('admin.quellenGespeichert')); } catch (error) { toast(error.message, 'error'); }
            },
            dataset: { source: source.id },
          }), h('i'))))]));
      };
      get('/osint/sources').then(drawSources).catch((error) => clear(sourcesBox, h('p', { class: 'form-error' }, error.message)));
      content.append(
        h('section', { class: 'panel glass' }, h('h3', {}, t('admin.rechercheInOeffentlichenQuellen2')),
          h('p', { class: 'muted' }, t('admin.passiveRechercheZuDomains')),
          h('div', { class: 'form' }, control('osint_enabled'), h('div', { class: 'form-row' }, control('osint_roles'), control('osint_dns_resolver')),
            h('div', { class: 'form-row' }, control('osint_retention_days'), control('osint_dossier_retention_days')), control('osint_match_threshold'))),
        h('section', { class: 'panel glass' }, h('h3', {}, t('admin.nachrechercheBeiFunden')),
          h('p', { class: 'muted' }, t('admin.wasEineRechercheFindet')),
          h('div', { class: 'form' }, control('osint_followup')),
          h('p', { class: 'note' }, icon('info', 14), h('span', {}, t('admin.kostenImHandelsregisterNormal')))),
        h('section', { class: 'panel glass' }, h('h3', {}, t('admin.kiErmittlerSelbststaendigeSuche')),
          h('p', { class: 'muted' }, t('admin.nachDenFestenPruefungen')),
          h('div', { class: 'form' }, control('osint_scout'), modelControl('osint_scout_model'),
            h('div', { class: 'form-row' }, control('osint_scout_agents'), control('osint_scout_radius_km')), control('osint_jobs_client_id')),
          h('p', { class: 'note' }, icon('shield', 14), h('span', {}, t('admin.leitplankenBleibenNurOeffentlich')))),
        h('section', { class: 'panel glass' }, h('h3', {}, t('admin.handelsregisterOpenregister')),
          h('p', { class: 'muted' }, t('admin.mitEinemSchluesselFuer')),
          h('div', { class: 'form' }, keyLink('openregister_api_key'), control('osint_register_financials')),
          h('p', { class: 'note' }, icon('info', 14), h('span', {}, t('admin.kostenDerKostenloseZugang'))),
          h('p', { class: 'note' }, icon('shield', 14), h('span', {}, t('admin.gisNutztAusschliesslichDie'), h('a', { href: 'https://docs.openregister.de', target: '_blank', rel: 'noopener noreferrer' }, t('admin.dokumentation')),
            t('admin.derSchluesselGehtIm')))),
        h('section', { class: 'panel glass' }, h('h3', {}, t('admin.kiAnalyse')),
          h('p', { class: 'muted' }, t('admin.nachDenRegelbasiertenPruefungen')),
          h('div', { class: 'form' }, control('osint_ai_enabled'), modelControl('osint_ai_model')),
          h('p', { class: 'note' }, icon('info', 14), h('span', {}, t('admin.tragenSieDieModellkennung')))),
        h('section', { class: 'panel glass' }, h('h3', {}, t('admin.websiteBilderUndAusschreibungen')),
          h('p', { class: 'muted' }, t('admin.gisLiestImpressumKontakt')),
          h('div', { class: 'form' }, control('osint_vision_enabled'), modelControl('osint_vision_model', 'vision'), keyLink('google_vision_api_key'), control('osint_reverse_max')),
          h('p', { class: 'note' }, icon('info', 14), h('span', {}, t('admin.bildanalyseDieFotosGehen'))),
          h('p', { class: 'note' }, icon('shield', 14), h('span', {}, t('admin.sozialeNetzwerkeWieLinkedin')))),
        h('section', { class: 'panel glass' }, h('h3', {}, t('admin.standortbilder')),
          h('p', { class: 'muted' }, t('admin.zumFirmensitzLaedtGis')),
          h('div', { class: 'form' }, keyLink('mapillary_access_token'), control('osint_orthophoto_wms')),
          h('p', { class: 'note' }, icon('info', 14), h('span', {}, t('admin.luftbilderKommenVonDen'))),
          h('p', { class: 'note' }, icon('shield', 14), h('span', {}, t('admin.keineLiveOderVerkehrskameras')))),
        h('section', { class: 'panel glass' }, h('header', { class: 'row' }, h('h3', { class: 'grow' }, t('admin.sanktionslisten')),
          h('button', {
            class: 'btn', type: 'button',
            onClick: async (event) => {
              const button = event.currentTarget;
              button.disabled = true;
              clear(button, h('span', { class: 'spinner' }), t('admin.wirdGeladen'));
              try {
                const res = await post('/osint/sanctions/refresh?wait=1');
                drawLists(res.status);
                const failed = res.results.filter((r) => !r.ok);
                toast(failed.length ? t('admin.notLoaded', { list: failed.map((r) => r.message).join(' · ') }) : t('admin.alleListenAktualisiert'), failed.length ? 'error' : 'info');
              } catch (error) { toast(error.message, 'error'); }
              clear(button, icon('refresh', 15), t('admin.listenAktualisieren'));
              button.disabled = false;
            },
          }, icon('refresh', 15), t('admin.listenAktualisieren'))),
          h('p', { class: 'muted' }, t('admin.dieAmtlichenListenWerden')),
          listsBox),
        h('section', { class: 'panel glass' }, h('h3', {}, t('admin.quellen')),
          h('p', { class: 'muted' }, t('admin.abgeschalteteQuellenFragtGis')),
          sourcesBox));
    } else if (tab === 'sprache') {
      const statusBox = h('div', { class: 'test-result' }, h('span', { class: 'spinner' }));
      voiceStatus(true).then((v) => clear(statusBox,
        h('p', { class: v.stt ? 'ok-line' : 'form-error' }, icon(v.stt ? 'check' : 'alert', 14), v.stt ? t('admin.sttOk', { label: v.stt_label, model: v.stt_model }) : v.stt_error),
        h('p', { class: v.tts ? 'ok-line' : 'form-error' }, icon(v.tts ? 'check' : 'alert', 14), v.tts ? t('admin.ttsOk', { label: v.tts_label, model: v.tts_model }) : v.tts_error),
        !v.stt && /Lokal-Modus/.test(v.stt_error || '') ? h('p', { class: v.telegram_stt ? 'ok-line' : 'muted' }, icon(v.telegram_stt ? 'check' : 'info', 14),
          v.telegram_stt ? t('admin.telegramSprachnachrichtenVoxtralSchreibt') : t('admin.telegramSttFail', { error: v.telegram_stt_error })) : null,
        h('p', { class: 'muted' }, icon('info', 14), v.ffmpeg ? t('admin.ffmpegIstInstalliertGis')
          : t('admin.ffmpegFehltMp3M4a'))));
      const voiceKey = 'tts_voice';
      const voiceInput = h('input', { type: 'text', value: dirty[voiceKey] ?? item(voiceKey).value, list: 'voice-list', onInput: (e) => { dirty[voiceKey] = e.target.value; saveBar.hidden = false; } });
      const voiceList = h('datalist', { id: 'voice-list' });
      get('/voice/voices').then((voices) => clear(voiceList, voices.map((v) => h('option', { value: v.id }, `${v.name} – ${v.language}${v.gender ? `, ${v.gender}` : ''}`)))).catch(() => {});
      const testResult = h('div', { class: 'test-result' });
      const testBtn = h('button', {
        class: 'btn', type: 'button',
        onClick: async () => {
          speaker.unlock();
          if (Object.keys(dirty).length) { toast(t('admin.bitteZuerstSpeichern')); return; }
          clear(testResult, h('span', { class: 'spinner' }), t('admin.stimmeWirdErzeugt'));
          try {
            await speaker.say(t('admin.voiceSample', { company: state.company || t('admin.yourCompany') }),
              { onStart: () => clear(testResult, h('p', { class: 'ok-line' }, icon('volume', 14), t('admin.voiceSpeaking'))) });
            clear(testResult, h('p', { class: 'ok-line' }, icon('check', 14), t('admin.dieSprachausgabeFunktioniert')));
          } catch (error) { clear(testResult, h('p', { class: 'form-error' }, icon('alert', 14), error.message)); }
        },
      }, icon('volume', 15), t('admin.stimmeTesten'));
      content.append(
        h('section', { class: 'panel glass' }, h('h3', {}, t('admin.mitGisSprechen')),
          h('p', { class: 'muted' }, t('admin.imGespraechTeilenSich')),
          h('div', { class: 'form' }, control('voice_enabled'), control('telegram_voice_reply'), control('telegram_stt_cloud')), statusBox),
        h('section', { class: 'panel glass' }, h('h3', {}, t('admin.zuhoerenSpracherkennung')),
          h('p', { class: 'muted' }, t('admin.wandeltAufnahmenSprachnachrichtenAudiodateien')),
          h('div', { class: 'form' }, h('div', { class: 'form-row' }, control('stt_provider'), control('stt_model')), control('stt_language'))),
        h('section', { class: 'panel glass' }, h('h3', {}, t('admin.thinkHead')),
          h('p', { class: 'muted' }, t('admin.diesesModellFuehrtDas')),
          h('div', { class: 'form' }, h('div', { class: 'form-row' }, control('voice_provider'), control('voice_model')))),
        h('section', { class: 'panel glass' }, h('h3', {}, t('admin.speakHead')),
          h('p', { class: 'muted' }, t('admin.voxtralTtsLiestDie')),
          h('div', { class: 'form' }, h('div', { class: 'form-row' }, control('tts_provider'), control('tts_model')),
            field(settingSpec(item(voiceKey)).label, h('div', {}, voiceInput, voiceList), settingSpec(item(voiceKey)).help)),
          h('div', { class: 'voice-test' }, testBtn), testResult),
        localVoicePanel({ onSwitch: () => { delete dirty.tts_provider; load(); } }));
    } else if (tab === 'telegram') {
      const status = h('div', { class: 'test-result' });
      get('/telegram/status').then((s) => clear(status, s.running
        ? h('p', { class: 'ok-line' }, icon('check', 14), tn('admin.botConnected', s.linked_users, { name: s.username }))
        : h('p', { class: s.error ? 'form-error' : 'muted' }, s.error || (s.enabled ? t('admin.botIstNichtVerbunden') : t('admin.botIstAusgeschaltet')))));
      content.append(h('section', { class: 'panel glass' }, h('h3', {}, t('admin.telegramBot')),
        h('p', { class: 'muted' }, t('admin.ueberTelegramKannGis')),
        h('ol', { class: 'howto' }, h('li', {}, t('admin.inTelegram'), h('code', {}, '@BotFather'), t('admin.oeffnen'), h('code', {}, '/newbot'), t('admin.sendenUndDenBot')),
          h('li', {}, t('admin.tokenHierEintragenBot')),
          h('li', {}, t('admin.mitarbeitendeVerknuepfenIhrKonto'))),
        h('div', { class: 'form' }, keyLink('telegram_bot_token'), control('telegram_enabled')), status),
      h('section', { class: 'panel glass' }, h('h3', {}, t('admin.quellenLinks')), h('div', { class: 'form' }, control('public_base_url'))));
    } else if (tab === 'whatsapp') {
      content.append(
        h('section', { class: 'panel glass' }, h('h3', {}, t('admin.whatsappAgent')),
          h('p', { class: 'muted' }, t('admin.jedePersonImportiertIhre')),
          h('div', { class: 'form' }, control('social_enabled'), control('social_roles'))),
        h('section', { class: 'panel glass' }, h('h3', {}, t('admin.sprachnachrichtenUndBilder')),
          h('p', { class: 'muted' }, t('admin.mitMedienExportierteChats')),
          h('div', { class: 'form' }, h('div', { class: 'form-row' }, control('social_transcribe'), control('social_max_audio')),
            h('div', { class: 'form-row' }, control('social_vision'), control('social_max_images')), control('social_vision_model'), control('social_keep_images')),
          h('p', { class: 'note' }, icon('info', 14), h('span', {}, t('admin.voxtralNutztDenMistral')))),
        h('section', { class: 'panel glass' }, h('h3', {}, t('admin.kiEinschaetzungUndEntwuerfe')),
          h('p', { class: 'muted' }, t('admin.einSprachmodellBeschreibtDas')),
          h('div', { class: 'form' }, control('social_ai_enabled'), control('social_ai_model'))),
        h('section', { class: 'panel glass' }, h('h3', {}, t('admin.befinden')),
          h('p', { class: 'muted' }, t('admin.selbstbeobachtungFuerDieEinzelne')),
          h('div', { class: 'form' }, control('social_wellbeing'))),
        h('p', { class: 'note' }, icon('shield', 14), h('span', {}, t('admin.gisVerbindetSichNie'))));
    } else if (tab === 'radar') {
      content.append(
        h('section', { class: 'panel glass' }, h('h3', {}, t('admin.kiRadar')),
          h('p', { class: 'muted' }, t('admin.gisPrueftLaufendDie')),
          h('div', { class: 'form' }, control('radar_enabled'), control('radar_roles'), h('div', { class: 'form-row' }, control('radar_model_interval'), control('radar_retention_days')))),
        h('section', { class: 'panel glass' }, h('h3', {}, t('admin.wasIstWichtig')),
          h('p', { class: 'muted' }, t('admin.neueModellkennungenSindImmer')),
          h('div', { class: 'form' }, control('radar_keywords'), control('radar_mute'), control('radar_ai_enabled'), control('radar_ai_model'))),
        h('section', { class: 'panel glass' }, h('h3', {}, t('admin.modellListenWeitererAnbieter')),
          h('p', { class: 'muted' }, t('admin.openaiAnthropicUndMistral')),
          h('div', { class: 'form' }, keyLink('radar_google_api_key'), keyLink('radar_xai_api_key'), keyLink('radar_deepseek_api_key'), keyLink('radar_github_token'))),
        h('section', { class: 'panel glass' }, h('h3', {}, t('admin.xProfile')),
          h('p', { class: 'muted' }, t('admin.gisLiestXAusschliesslich')),
          h('ol', { class: 'howto' }, h('li', {}, t('admin.imXEntwicklerportalConsole')),
            h('li', {}, t('admin.denBearerTokenDer')),
            h('li', {}, t('admin.unterKiRadarQuellen'))),
          h('div', { class: 'form' }, keyLink('radar_x_bearer_token'), h('div', { class: 'form-row' }, control('radar_x_monthly_posts'), control('radar_x_interval')))),
        h('section', { class: 'panel glass' }, h('h3', {}, t('admin.instagramProfile')),
          h('p', { class: 'muted' }, t('admin.gisLiestInstagramAusschliesslich')),
          h('ol', { class: 'howto' }, h('li', {}, t('admin.einEigenesInstagramKonto')),
            h('li', {}, t('admin.aufDevelopersFacebookCom')),
            h('li', {}, t('admin.schluesselUndDieKennung'))),
          h('div', { class: 'form' }, keyLink('radar_instagram_token'), control('radar_instagram_user_id'))),
        h('p', { class: 'note' }, icon('shield', 14), h('span', {}, t('admin.gisMeldetSichBei'))));
    } else if (tab === 'email') {
      content.append(h('section', { class: 'panel glass' }, h('h3', {}, t('admin.eMailsAbrufenUnd')),
        h('p', { class: 'muted' }, t('admin.gisLiestMailsAus')),
        h('div', { class: 'form' }, control('mail_enabled'), h('div', { class: 'form-row' }, control('mail_days'), control('mail_include_sent')),
          control('mail_ai_enabled'), control('mail_ai_model'), control('mail_auto_todos'))));
      content.append(h('section', { class: 'panel glass' }, h('h3', {}, t('admin.eMailVersandSmtp')),
        h('p', { class: 'muted' }, t('admin.erstMitSmtpZugangsdaten')),
        h('div', { class: 'form' }, h('div', { class: 'form-row' }, control('smtp_host'), control('smtp_port')),
          h('div', { class: 'form-row' }, control('smtp_user'), control('smtp_from')), keyLink('smtp_password'))));
    } else if (tab === 'aufnahmen') {
      content.append(h('section', { class: 'panel glass' }, h('h3', {}, 'Plaud'), h('p', { class: 'muted' }, t('rec.settingsText')),
        h('div', { class: 'form' }, control('plaud_enabled'), control('plaud_interval_min'), control('plaud_ai_enabled'), control('plaud_auto_board'), control('plaud_topics'), control('plaud_ai_model')),
        h('div', {}, h('a', { class: 'btn', href: '#/aufnahmen' }, icon('mic', 16), t('rec.openPage')))));
    } else if (tab === 'server') {
      renderServerTab(content).catch((error) => content.append(h('p', { class: 'form-error' }, error.message)));
    } else if (tab === 'sicherung') {
      renderBackupTab(content).catch((error) => content.append(h('p', { class: 'form-error' }, error.message)));
    } else if (tab === 'updates') {
      renderUpdatesTab(content).catch((error) => content.append(h('p', { class: 'form-error' }, error.message)));
    } else if (tab === 'allgemein') {
      content.append(h('section', { class: 'panel glass' }, h('h3', {}, t('admin.unternehmen')),
        h('div', { class: 'form' }, control('company_name'), control('public_base_url'), control('allow_registration'))),
      h('section', { class: 'panel glass' }, h('h3', {}, icon('bell', 18), ` ${t('admin.notifications')}`),
        h('p', { class: 'muted' }, t('admin.gisSchicktMitteilungenUeber')),
        h('div', { class: 'form' }, control('push_enabled'), control('push_preview'))));
    } else {
      const enc = data.encryption;
      content.append(h('section', { class: 'panel glass' }, h('h3', {}, t('admin.verschluesselung')),
        h('dl', { class: 'facts wide' },
          h('dt', {}, t('admin.datenbanken')), h('dd', {}, `${enc.cipher} (SQLCipher ${enc.sqlcipher.split(' ')[0]})`),
          h('dt', {}, t('admin.umfang')), h('dd', {}, t('admin.hauptdatenbankUndJedeWissensdatenbank')),
          h('dt', {}, t('admin.schluessel')), h('dd', {}, t('admin.perHkdfSha256Aus')),
          h('dt', {}, t('admin.apiKeysTokens')), h('dd', {}, t('admin.zusaetzlichFeldweiseMitAes')),
          h('dt', {}, t('admin.passwoerter')), h('dd', {}, t('admin.nurAlsArgon2idHash')),
          h('dt', {}, t('admin.sitzungen')), h('dd', {}, t('admin.httponlyCookieInDer'))),
        h('p', { class: 'note' }, icon('alert', 14), t('admin.sichernSieDenHauptschluessel'))));
      renderOverrideSection(content).catch((error) => content.append(h('p', { class: 'form-error' }, error.message)));
    }
    const problems = keys ? keys.counts.fehler + keys.items.filter((i) => i.level === 'empfohlen' && i.state === 'fehlt').length : 0;
    const go = (id) => { tab = id; history.replaceState(null, '', `#/einstellungen?tab=${id}`); draw(); window.scrollTo?.({ top: 0 }); };
    const [, label] = TABS().find(([id]) => id === tab);
    clear(page,
      h('header', { class: 'page-head' }, h('div', {}, h('h1', {}, t('admin.einstellungen')), h('p', { class: 'muted' }, t('admin.nurAdministratorenSehenDiesen')))),
      h('div', { class: 'settings-layout' },
        h('nav', { class: 'settings-nav glass', 'aria-label': t('admin.einstellungen') },
          NAV().map(([section, tabs]) => h('div', { class: 'settings-nav-group' },
            h('span', { class: 'settings-nav-title' }, section),
            tabs.filter(([id]) => shown(id)).map(([id, text, iconName]) => h('button', {
              type: 'button', class: tab === id ? 'active' : '', 'aria-current': tab === id ? 'page' : null, onClick: () => go(id),
            }, icon(iconName, 16), h('span', { class: 'grow' }, text),
            id === 'schluessel' && keys ? h('span', { class: `nav-count ${problems ? 'warn' : ''}`, title: problems ? t('admin.fehlerOderEmpfohleneSchluessel') : t('admin.navConfigured') },
              problems ? String(problems) : `${keys.counts.ok + keys.counts.gesetzt}/${keys.total}`) : null))))),
        h('div', { class: 'settings-main' },
          tab === 'schluessel' ? null : h('header', { class: 'settings-section-head' }, h('h2', {}, label), h('p', { class: 'muted' }, TAB_INTRO()[tab])),
          content, saveBar)));
  }

  async function refreshKeys() {
    keys = await loadKeys();
    keysCtx.keys = keys;
  }
  keysCtx.refreshKeys = refreshKeys;

  async function load() {
    [data, keys, ownRechner] = await Promise.all([get('/settings'), loadKeys(), loadOwnRechner()]);
    keysCtx.keys = keys;
    if (!shown(tab)) tab = 'ki';
    draw();
  }
  keysCtx.reload = load;
  await load();
}

// --- Protokoll ------------------------------------------------------------------
const ACTIONS = () => ({
  server_import: t('admin.datenUebernommen'), server_export: t('admin.datenAufServerUebertragen'), setup: t('admin.ersteinrichtung'), login: t('admin.anmeldung'), login_failed: t('admin.fehlgeschlageneAnmeldung'), register: t('admin.registrierung'),
  password_changed: t('admin.passwortGeaendert'), user_created: t('admin.kontoAngelegt2'), user_updated: t('admin.kontoGeaendert'),
  settings_changed: t('admin.einstellungenGeaendert'), systemprompt_changed: t('admin.systempromptGeaendert'), kb_created: t('admin.wissensdatenbankAngelegt'), kb_updated: t('admin.wissensdatenbankGeaendert'),
  kb_deleted: t('admin.wissensdatenbankGeloescht'), kb_reindexed: t('admin.neuIndexiert'), document_uploaded: t('admin.dokumentHochgeladen'),
  document_deleted: t('admin.dokumentGeloescht'), skill_created: t('admin.skillAngelegt'), skill_updated: t('admin.skillGeaendert'),
  skill_deleted: t('admin.skillGeloescht'), tool_toggled: t('admin.toolUmgeschaltet'), telegram_linked: t('admin.telegramVerknuepft'),
  telegram_sent: t('admin.telegramNachrichtGesendet'), email_sent: t('admin.eMailGesendet'),
  schedule_created: t('admin.auftragAngelegt'), schedule_deleted: t('admin.auftragGeloescht'),
  osint_case: t('admin.osintRecherche'), osint_case_deleted: t('admin.rechercheGeloescht'), osint_file_cleaned: t('admin.dateiBereinigt'),
  osint_sanctions_refresh: t('admin.sanktionslistenGeladen'), osint_sources_changed: t('admin.osintQuellenGeaendert'),
  osint_dossier_created: t('admin.rechercheAkteAngelegt'), osint_dossier_deleted: t('admin.rechercheAkteGeloescht'),
  radar_source_added: t('admin.kiRadarQuelleHinzugefuegt'), radar_source_deleted: t('admin.kiRadarQuelleEntfernt'),
  social_chat_imported: t('admin.whatsappChatImportiert'), social_contact_analyzed: t('admin.whatsappKontaktEingeschaetzt'), social_profile_analyzed: t('admin.whatsappProfilErstellt'),
  social_draft_approved: t('admin.whatsappEntwurfFreigegeben'), social_contact_deleted: t('admin.whatsappKontaktGeloescht'), social_chat_deleted: t('admin.whatsappChatGeloescht'), social_all_deleted: t('admin.whatsappDatenGeloescht'),
  backup_configured: t('admin.auditBackupConfigured'), backup_started: t('admin.auditBackupStarted'), backup_restored: t('admin.auditBackupRestored'),
  backup_code_changed: t('admin.auditBackupCode'), backup_password_wrong: t('admin.auditBackupPassword'), health_repair: t('admin.auditHealthRepair'),
  stimme_gewaehlt: t('admin.auditVoiceChosen'), stimme_laden: t('admin.auditVoiceLoad'), stimme_entfernt: t('admin.auditVoiceRemoved'),
});

export async function renderAudit(main) {
  const rows = await get('/audit');
  clear(main, h('div', { class: 'page' },
    h('header', { class: 'page-head' }, h('div', {}, h('h1', {}, t('admin.protokoll')), h('p', { class: 'muted' }, t('admin.sicherheitsrelevanteVorgaengeDerLetzten')))),
    h('section', { class: 'panel glass' }, h('div', { class: 'table-wrap' }, h('table', { class: 'data' },
      h('thead', {}, h('tr', {}, h('th', {}, t('admin.zeitpunkt')), h('th', {}, t('admin.vorgang')), h('th', {}, t('admin.wer')), h('th', {}, t('common.details')), h('th', {}, 'IP'))),
      h('tbody', {}, rows.map((row) => h('tr', {},
        h('td', {}, dateTime(row.ts)),
        h('td', {}, h('span', { class: `badge ${row.action === 'login_failed' ? 'failed' : ''}` }, ACTIONS()[row.action] || row.action)),
        h('td', {}, row.actor || '–'), h('td', {}, row.detail || '–'), h('td', { class: 'muted' }, row.ip || '–')))))))));
}
