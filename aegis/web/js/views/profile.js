// Eigenes Profil: Name, Passwort, Gedächtnis, Telegram-Verknüpfung.
// i18n: all texts from the catalog
import { del, get, patch, post, put } from '../api.js';
import { ROLE_LABELS, state } from '../app.js';
import { clear, confirmDialog, field, h, icon, initials, num, relTime, toast } from '../ui.js';
import { desktopApp, install, installMode, installSteps, onInstallChange, viewportReport } from '../pwa.js';
import { check as checkDrops } from '../drops.js';
import { farbweltPicker } from '../farbwahl.js';
import { applyWinter, previewWinter, winterInfo } from '../winter.js';
import { LANGUAGES, browserLanguage, languageChoice, lazy, locale, setLanguage, t, tn } from '../i18n.js';
import { contrastChoice, setContrast } from '../zugang.js';
import { currentSubscription, disablePush, enablePush, pushSupport, supportText } from '../push.js';

const DROP_STATUS = lazy(() => ({ abgelegt: t('profile.abgelegt'), wartet: t('profile.wartet'), verworfen: t('profile.verworfen') }));

/** „Ablage auf dem Rechner“: wohin Ægis Dateien legt und was zuletzt abgelegt wurde. */
function dropPanel() {
  const desktop = desktopApp();
  const panel = h('section', { class: 'panel glass drop-panel', id: 'ablage' });
  const draw = async () => {
    let data;
    try { data = await get('/drops'); } catch { return; }
    const folder = data.local ? data.folder : (desktop ? t('profile.dokumenteGisAufDiesem') : '');
    clear(panel,
      h('h3', {}, icon('folder', 18), t('profile.ablageAufDemRechner')),
      h('p', { class: 'muted' }, t('profile.sagenSieImChat')),
      folder
        ? h('p', { class: 'ok-line' }, icon('check', 16), t('profile.gisOrdner'), h('code', {}, folder))
        : h('p', { class: 'muted' }, icon('server', 14), t('profile.gisLaeuftAufEinem')),
      desktop?.openDropFolder ? h('div', { class: 'desktop-actions' },
        h('button', { class: 'btn', type: 'button', onClick: () => desktop.openDropFolder() }, icon('folder', 16), t('profile.ordnerOeffnen')),
        h('button', { class: 'btn', type: 'button', onClick: () => desktop.chooseDropFolder() }, icon('edit', 16), t('profile.anderenOrdnerWaehlen'))) : null,
      data.drops.length
        ? h('ul', { class: 'drop-list' }, data.drops.slice(0, 10).map((drop) => h('li', {},
          icon('file', 16),
          h('span', { class: 'drop-name' }, h('strong', {}, drop.name),
            h('small', { class: 'muted' }, [drop.path || (drop.subfolder ? t('profile.gis', { subfolder: drop.subfolder }) : 'Ægis/'), drop.device ? ` · ${drop.device}` : '', ` · ${relTime(drop.created_at)}`].join(''))),
          h('span', { class: `pill ${drop.status}` }, DROP_STATUS[drop.status] || drop.status),
          h('a', { class: 'icon-btn', href: drop.url, download: drop.name, title: t('profile.herunterladen'), 'aria-label': t('profile.downloadName', { name: drop.name }) }, icon('download', 14)))))
        : h('p', { class: 'muted small' }, t('profile.nochNichtsAbgelegt')));
  };
  draw();
  const onDesktop = (event) => {
    if (!panel.isConnected) { window.removeEventListener('aegis:desktop', onDesktop); return; }
    if (['dropFolder', 'drop'].includes(event.detail?.type)) setTimeout(draw, 300);
  };
  window.addEventListener('aegis:desktop', onDesktop);
  checkDrops();
  return panel;
}

const SCALES = lazy(() => [['auto', t('profile.automatisch')], ['0.9', '90 %'], ['1', '100 %'], ['1.15', '115 %'], ['1.3', '130 %'], ['1.5', '150 %'], ['1.75', '175 %'], ['2', '200 %']]);

/** „Anzeige“: Größe der Oberfläche auf diesem Gerät (js/scale.js). Automatisch vergrößert Ægis auf 27/32-Zoll-Monitoren. */
function scalePanel() {
  const panel = h('section', { class: 'panel glass scale-panel', id: 'anzeige' });
  const draw = () => {
    const now = window.aegisScale || { scale: 1, auto: 1, wahl: 'auto' };
    const pct = (value) => `${Math.round(value * 100)} %`;
    clear(panel,
      h('h3', {}, icon('monitor', 18), t('profile.anzeige')),
      h('p', { class: 'muted' }, t('profile.wieGrossGisAuf')),
      h('div', { class: 'segmented scale-choice', role: 'radiogroup', 'aria-label': t('profile.groesseDerOberflaeche') }, SCALES.map(([value, label]) => {
        const on = String(now.wahl) === value;
        return h('button', {
          type: 'button', role: 'radio', 'aria-checked': String(on), class: on ? 'active' : '', 'data-scale': value,
          onClick: () => { window.aegisSetScale?.(value); draw(); },
        }, label);
      })),
      h('p', { class: 'muted small scale-now' }, now.wahl === 'auto'
        ? t('profile.geradePassendZuDiesem', { pct: pct(now.scale), width: screen.width, height: screen.height })
        : t('profile.festAufAutomatischWaeren', { pct: pct(now.scale), pct2: pct(now.auto) }),
      t('profile.giltNurAufDiesem')),
      h('h4', {}, t('a11y.contrast')),
      h('p', { class: 'muted' }, t('a11y.contrastText')),
      h('div', { class: 'segmented contrast-choice', role: 'radiogroup', 'aria-label': t('a11y.contrast') }, ['auto', 'hoch'].map((value) => h('button', {
        type: 'button', role: 'radio', 'aria-checked': String(contrastChoice() === value), class: contrastChoice() === value ? 'active' : '',
        onClick: () => { setContrast(value); draw(); },
      }, t(`a11y.contrast.${value}`)))),
      phoneLine());
  };
  // iPhone-App (0.60.2): was iOS meldet und wie Ægis ausgleicht – hilft, wenn unten doch ein Rand bleibt
  const phoneLine = () => {
    const v = viewportReport();
    if (!v || !document.documentElement.classList.contains('standalone')) return null;
    const how = { streifen: t('profile.streifenUntenAlsTeil'), keiner: t('profile.keinAusgleichNoetig') }[v.mode];
    return h('p', { class: 'muted small phone-viewport' },
      t('profile.iphoneAppBildschirmSeite', { screen: v.screen, page: v.page, how, v4: version ? t('profile.gis2', { version }) : '' }));
  };
  let version = '';
  get('/health').then((r) => { version = r.version || ''; if (panel.isConnected) draw(); }).catch(() => {});
  draw();
  const onScale = () => { if (!panel.isConnected) { window.removeEventListener('aegis:anzeige', onScale); return; } draw(); };
  window.addEventListener('aegis:anzeige', onScale);
  return panel;
}

/** Language of the interface (nightly list L1): Automatic (browser), Deutsch, English – stored on the server, the same on
 *  every device. All texts of this panel come from the catalog (aegis/web/i18n/). */
function languagePanel() {
  const panel = h('section', { class: 'panel glass lang-panel', id: 'sprache' });
  const draw = () => {
    const chosen = languageChoice();
    const sample = `${new Date(2026, 11, 24, 18, 30).toLocaleString(locale(), { dateStyle: 'medium', timeStyle: 'short' })} · ${num(1234567)}`;
    const options = [['', `${t('lang.auto')} – ${t('lang.autoHint', { lang: LANGUAGES[browserLanguage()].label })}`],
      ...Object.entries(LANGUAGES).map(([code, info]) => [code, info.label])];
    clear(panel,
      h('h3', {}, icon('globe', 18), ` ${t('lang.title')}`),
      h('p', { class: 'muted' }, t('lang.intro')),
      h('div', { class: 'segmented lang-choice', role: 'radiogroup', 'aria-label': t('lang.title') }, options.map(([code, label]) => {
        const on = chosen === code;
        return h('button', {
          type: 'button', role: 'radio', 'aria-checked': String(on), class: on ? 'active' : '', lang: code || null, 'data-lang': code,
          onClick: async () => {
            try {
              await put('/sprache', { sprache: code });
              await setLanguage(code);
              toast(t('lang.saved', { lang: code ? LANGUAGES[code].label : t('lang.auto') }));
              if (panel.isConnected) draw();
            } catch (error) { toast(error.message, 'error'); }
          },
        }, label);
      })),
      h('p', { class: 'muted small lang-sample' }, t('lang.formats', { example: sample })));
  };
  draw();
  return panel;
}

/** „Farbwelt“: Akzentfarbe, Verlauf, Hintergrundlichter und Diagrammfarben der ganzen Oberfläche (js/farben.js). */
function farbPanel() {
  return h('section', { class: 'panel glass farb-panel', id: 'farbwelt' },
    h('h3', {}, icon('palette', 18), t('profile.farbwelt')),
    h('p', { class: 'muted' }, t('profile.dieFarbenVonGis')),
    farbweltPicker(), winterRow());
}

/** The winter look inside the colour panel: comes and goes by itself (js/winter.js), here to calm it down or turn it off. */
function winterRow() {
  const box = h('div', { class: 'winter-row', id: 'winter' });
  const day = (iso) => new Date(`${iso}T12:00`).toLocaleDateString(locale(), { day: 'numeric', month: 'long', year: 'numeric' });
  const draw = () => {
    const info = winterInfo();
    if (!info) return;
    const span = { from: day(info.from), until: day(info.until) };
    clear(box,
      h('h4', {}, icon('snow', 16), t('winter.title')),
      h('p', { class: 'muted' }, info.mode === 'aus' ? t('winter.off') : info.active ? t('winter.running', span) : t('winter.coming', span)),
      h('div', { class: 'winter-tools' },
        h('div', { class: 'segmented', role: 'radiogroup', 'aria-label': t('winter.title') }, ['an', 'ruhig', 'aus'].map((mode) => h('button', {
          type: 'button', role: 'radio', 'aria-checked': String(info.mode === mode), class: info.mode === mode ? 'active' : '', 'data-winter-mode': mode,
          onClick: async () => { try { applyWinter(await put('/winter', { mode })); draw(); } catch (error) { toast(error.message, 'error'); } },
        }, t(`winter.mode.${mode}`)))),
        info.active && info.mode === 'an' ? null : h('button', { class: 'btn', type: 'button', disabled: info.preview, onClick: () => { previewWinter(20000, () => { if (box.isConnected) draw(); }); draw(); } },
          icon('eye', 15), t(info.preview ? 'winter.previewing' : 'winter.preview'))));
  };
  draw();
  return box;
}

async function endpointHash(endpoint) {
  try {
    const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(endpoint));
    return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, '0')).join('').slice(0, 16);
  } catch { return ''; }
}

/** Mitteilungen: auf diesem Gerät ein-/ausschalten, Probe senden, Geräte verwalten. */
function pushPanel() {
  const panel = h('section', { class: 'panel glass push-panel' });
  const draw = async () => {
    let status;
    try { status = await get('/push'); } catch { return; }
    const desktop = desktopApp();
    const support = pushSupport();
    const subscription = await currentSubscription();
    const own = subscription ? await endpointHash(subscription.endpoint) : '';
    const busy = (button, fn) => async () => {
      button.disabled = true;
      try { await fn(); } catch (error) { toast(error.message, 'error'); }
      button.disabled = false;
      if (panel.isConnected) draw();
    };
    const head = h('h3', {}, icon('bell', 18), t('profile.mitteilungen'));
    const intro = h('p', { class: 'muted' }, t('profile.gisMeldetSichAuf'));
    if (!status.enabled) {
      clear(panel, head, h('p', { class: 'muted' }, t('profile.mitteilungenSindFuerDiese')));
      return;
    }
    let here;
    if (desktop) {
      const test = h('button', { class: 'btn', type: 'button' }, icon('send', 15), t('profile.probeMitteilung'));
      test.onclick = () => desktop.notify?.({ title: t('profile.gisProbeMitteilung'), body: t('profile.soSehenMitteilungenVon'), url: '/#/profil' });
      const allow = h('button', { class: 'btn primary', type: 'button', onClick: () => desktop.requestNotifications?.() }, icon('bell', 15), t('profile.mitteilungenErlauben'));
      here = [h('p', { class: 'ok-line' }, icon('check', 16), t('profile.dieMacAppZeigt')),
        h('div', { class: 'desktop-actions' }, allow, test)];
    } else if (subscription) {
      const test = h('button', { class: 'btn primary', type: 'button' }, icon('send', 15), t('profile.probeMitteilungSenden'));
      test.onclick = busy(test, async () => {
        const result = await post('/push/test');
        toast(result.sent ? tn('profile.probeMitteilungAnGeraet', result.sent) : t('profile.derPushDienstHat'), result.sent ? 'info' : 'error');
      });
      const off = h('button', { class: 'btn', type: 'button' }, t('profile.aufDiesemGeraetAusschalten'));
      off.onclick = busy(off, async () => { await disablePush(); toast(t('profile.mitteilungenAufDiesemGeraet')); });
      here = [h('p', { class: 'ok-line' }, icon('check', 16), t('profile.aufDiesemGeraetEingeschaltet')), h('div', { class: 'desktop-actions' }, test, off)];
    } else if (support === 'ok') {
      const on = h('button', { class: 'btn primary', type: 'button' }, icon('bell', 15), t('profile.aufDiesemGeraetEinschalten'));
      on.onclick = busy(on, async () => { await enablePush(status.public_key); toast(t('profile.mitteilungenSindEingeschaltet')); });
      here = h('div', {}, on);
    } else {
      here = h('p', { class: 'hint-line' }, icon('alert', 15), supportText(support));
    }
    const devices = status.devices.length ? h('ul', { class: 'device-list' }, status.devices.map((device) => h('li', {},
      icon(/iPhone|Android/.test(device.label) ? 'phone' : 'monitor', 17),
      h('div', {}, h('strong', {}, device.label, device.endpoint_hash === own ? h('span', { class: 'badge ok' }, t('profile.diesesGeraet')) : null),
        h('small', { class: 'muted' }, t('profile.ueberSeit', { service: device.service, created_at: relTime(device.created_at) })
          + (device.failures ? tn('profile.fehlversuch', device.failures) : ''))),
      h('button', {
        class: 'icon-btn', type: 'button', title: t('profile.geraetEntfernen'), 'aria-label': t('profile.removeName', { name: device.label }),
        onClick: async () => {
          try {
            if (device.endpoint_hash === own) await disablePush(); else await del(`/push/devices/${device.id}`);
          } catch (error) { toast(error.message, 'error'); }
          draw();
        },
      }, icon('trash', 14)))))
      : null;
    clear(panel, head, intro, here, devices ? [h('h4', {}, t('profile.ihreGeraete')), devices] : null);
  };
  draw();
  return panel;
}

/** „Ægis als App“: Status und Anleitung passend zu Gerät und Browser. */
function appPanel() {
  const desktop = desktopApp();
  if (desktop) {
    return h('section', { class: 'panel glass app-panel' },
      h('h3', {}, icon('spark', 18), t('profile.gisFuerMac')),
      h('p', { class: 'ok-line' }, icon('check', 16), t('profile.versionDasBackendLaeuft', { version: desktop.version })),
      h('p', { class: 'muted' }, t('profile.neueStaendeKommenUeber')),
      h('div', { class: 'desktop-actions' },
        h('a', { class: 'btn primary', href: '#/einstellungen?tab=updates' }, icon('refresh', 16), t('profile.updates')),
        h('button', { class: 'btn', type: 'button', onClick: () => desktop.openDataFolder() }, icon('folder', 16), t('profile.datenordnerZeigen'))));
  }
  const panel = h('section', { class: 'panel glass app-panel' });
  const draw = () => {
    const mode = installMode();
    clear(panel,
      h('h3', {}, icon('phone', 18), t('profile.gisAlsApp')),
      mode === 'installiert'
        ? h('p', { class: 'ok-line' }, icon('check', 16), t('profile.gisLaeuftAufDiesem'))
        : [
          h('p', { class: 'muted' }, t('profile.aufHandyTabletOder')),
          mode === 'knopf'
            ? h('div', {}, h('button', { class: 'btn primary', type: 'button', onClick: install }, icon('download', 16), t('profile.jetztInstallieren')))
            : h('ol', { class: 'install-steps' }, installSteps(mode).map(([glyph, text]) => h('li', {}, h('span', { class: 'step-icon' }, icon(glyph, 18)), h('span', {}, text)))),
        ]);
  };
  draw();
  const stop = onInstallChange(() => { if (panel.isConnected) draw(); else stop(); });
  return panel;
}

/** iPhone widget (Claude app): brain and running tasks on the home screen – details on its own page. */
function widgetPanel() {
  return h('section', { class: 'panel glass' },
    h('h3', {}, icon('phone', 18), t('profile.iphoneWidget')),
    h('p', { class: 'muted' }, t('profile.kiGehirnUndLaufende')),
    h('a', { class: 'btn', href: '#/profil/widget' }, icon('spark', 16), t('profile.widgetEinrichten')));
}

export async function renderProfile(main) {
  const page = h('div', { class: 'page narrow' });
  clear(main, page);

  const draw = async () => {
    const [me, telegram, memories] = await Promise.all([get('/me'), get('/telegram/status'), get('/memories')]);
    state.user = me;
    const name = h('input', { type: 'text', value: me.name });
    const department = h('input', { type: 'text', value: me.department, placeholder: t('profile.zBVertrieb') });
    const current = h('input', { type: 'password', autocomplete: 'current-password' });
    const next = h('input', { type: 'password', autocomplete: 'new-password', placeholder: t('profile.mindestens10Zeichen') });
    const linkBox = h('div', { class: 'test-result' });
    const memoryInput = h('input', { type: 'text', maxlength: 300, placeholder: t('profile.zBIchArbeite'), 'aria-label': t('profile.neuerGedaechtniseintrag') });

    clear(page,
      h('header', { class: 'page-head' }, h('div', { class: 'user-cell big' }, h('span', { class: 'avatar' }, initials(me.name)),
        h('div', {}, h('h1', {}, me.name), h('p', { class: 'muted' }, `${me.email} · ${ROLE_LABELS[me.role]}`)))),
      appPanel(),
      widgetPanel(),
      scalePanel(),
      farbPanel(),
      languagePanel(),
      dropPanel(),
      pushPanel(),
      h('section', { class: 'panel glass' }, h('h3', {}, t('profile.angaben')),
        h('form', {
          class: 'form',
          onSubmit: async (event) => {
            event.preventDefault();
            try { await patch('/me', { name: name.value, department: department.value }); toast(t('profile.profilGespeichert')); draw(); } catch (error) { toast(error.message, 'error'); }
          },
        }, h('div', { class: 'form-row' }, field(t('profile.name'), name), field(t('profile.abteilung'), department)),
        h('div', {}, h('button', { class: 'btn primary', type: 'submit' }, t('common.save'))))),
      h('section', { class: 'panel glass' }, h('h3', {}, t('profile.passwortAendern')),
        h('form', {
          class: 'form',
          onSubmit: async (event) => {
            event.preventDefault();
            try {
              await post('/me/password', { current_password: current.value, new_password: next.value });
              current.value = ''; next.value = '';
              toast(t('profile.passwortGeaendertAndereSitzungen'));
            } catch (error) { toast(error.message, 'error'); }
          },
        }, h('div', { class: 'form-row' }, field(t('profile.aktuellesPasswort'), current), field(t('profile.neuesPasswort'), next)),
        h('div', {}, h('button', { class: 'btn primary', type: 'submit' }, t('profile.passwortAendern'))))),
      h('section', { class: 'panel glass' },
        h('h3', {}, icon('memory', 18), t('profile.gedaechtnis'), h('span', { class: 'grow' }),
          memories.length ? h('button', {
            class: 'link small', type: 'button',
            onClick: async () => {
              if (!await confirmDialog(t('profile.gedaechtnisLeeren'), t('profile.gisVergisstAlleEintraege'), t('profile.allesVergessen'))) return;
              await del('/memories');
              toast(t('profile.gedaechtnisGeleert'));
              draw();
            },
          }, t('profile.allesVergessen')) : null),
        h('p', { class: 'muted' }, t('profile.wasHierStehtWeiss')),
        memories.length ? h('ul', { class: 'memory-list large' }, memories.map((memory) => h('li', {},
          h('span', {}, memory.text), h('small', { class: 'muted' }, relTime(memory.created_at)),
          h('button', {
            class: 'icon-btn', type: 'button', title: t('profile.vergessen'),
            onClick: async () => { try { await del(`/memories/${memory.id}`); } catch (error) { toast(error.message, 'error'); } draw(); },
          }, icon('trash', 14)))))
          : h('p', { class: 'muted small' }, t('profile.nochKeineEintraege')),
        h('form', {
          class: 'inline-form',
          onSubmit: async (event) => {
            event.preventDefault();
            try { await post('/memories', { text: memoryInput.value }); toast(t('profile.gemerkt')); draw(); } catch (error) { toast(error.message, 'error'); }
          },
        }, memoryInput, h('button', { class: 'btn', type: 'submit' }, icon('plus', 14), t('profile.merken')))),
      h('section', { class: 'panel glass' }, h('h3', {}, icon('telegram', 18), t('profile.telegram')),
        me.telegram_linked
          ? [h('p', { class: 'ok-line' }, icon('check', 14), t('profile.verknuepftGisAntwortetIhnen', { v1: me.telegram_username ? t('profile.withUsername', { telegram_username: me.telegram_username }) : '' })),
            h('button', { class: 'btn danger', type: 'button', onClick: async () => { await del('/me/telegram'); toast(t('profile.verknuepfungGeloest')); draw(); } }, t('profile.verknuepfungLoesen'))]
          : telegram.running
            ? [h('p', { class: 'muted' }, t('profile.verknuepfenSieIhrTelegram')),
              h('button', {
                class: 'btn primary', type: 'button',
                onClick: async () => {
                  let link;
                  try { link = await post('/me/telegram-link'); } catch (error) { toast(error.message, 'error'); return; }
                  clear(linkBox, h('p', {}, t('profile.oeffnenSie'), h('strong', {}, `@${link.bot_username}`), t('profile.inTelegramDerBot')),
                    h('code', { class: 'code-big telegram-code' }, link.code.replace(/(.{4})/, '$1 ')),
                    h('a', { class: 'btn', href: `https://t.me/${link.bot_username}`, target: '_blank', rel: 'noopener' }, icon('external', 14), t('profile.inTelegramOeffnen')));
                },
              }, t('profile.telegramVerbinden')), linkBox]
            : h('p', { class: 'muted' }, telegram.error
              ? t('profile.derTelegramBotLaeuft', { error: telegram.error })
              : t('profile.derTelegramBotIst'))));
  };
  await draw();
}
