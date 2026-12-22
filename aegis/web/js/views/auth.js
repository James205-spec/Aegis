// Sign-in, first setup and (if allowed) registration.
// i18n: all texts from the catalog
import { post } from '../api.js';
import { LANGUAGES, lang, setLanguage, t } from '../i18n.js';
import { clear, field, h, icon, orb } from '../ui.js';
import { restoreForm } from './sicherung.js';

// A language picked here (before anyone is signed in) is taken over by the account if it has no choice of its own yet
// (app.js boot → PUT /api/sprache). Only for this tab, so the next person on a shared computer starts fresh.
export const LOGIN_LANGUAGE = 'aegis-lang-login';

const codeFromLink = () => new URLSearchParams(location.hash.replace(/^#\/?/, '')).get('code') || '';

export function renderAuth(root, status, onDone) {
  let mode = status.setup_required ? 'setup' : 'login';

  const languageSwitch = () => h('div', { class: 'auth-lang', role: 'group', 'aria-label': t('auth.language') },
    icon('globe', 14),
    Object.entries(LANGUAGES).map(([code, { label }]) => h('button', {
      class: `link ${code === lang() ? 'active' : ''}`, type: 'button', lang: code, 'aria-pressed': String(code === lang()),
      onClick: async () => {
        if (code === lang()) return;
        try { sessionStorage.setItem(LOGIN_LANGUAGE, code); } catch { /* private mode */ }
        await setLanguage(code);
        draw();
      },
    }, label)));

  const draw = () => {
    const error = h('p', { class: 'form-error', role: 'alert', hidden: true });
    const name = h('input', { type: 'text', name: 'name', autocomplete: 'name', required: true, placeholder: t('auth.namePlaceholder') });
    const email = h('input', { type: 'email', name: 'email', autocomplete: 'username', required: true, placeholder: t('auth.emailPlaceholder') });
    const password = h('input', {
      type: 'password', name: 'password', required: true, minlength: mode === 'login' ? null : 10,
      autocomplete: mode === 'login' ? 'current-password' : 'new-password',
      placeholder: mode === 'login' ? t('auth.password') : t('auth.passwordMin'),
    });
    // The Docker installer prints a link with this code, so nobody else in the network can take a fresh Ægis (S2)
    const code = mode === 'setup' && status.setup_code
      ? h('input', { type: 'text', name: 'code', required: true, autocomplete: 'off', spellcheck: 'false', value: codeFromLink(), placeholder: 'XXXX-XXXX-XXXX' }) : null;
    const submit = h('button', { class: 'btn primary block', type: 'submit' },
      { setup: t('auth.createAdmin'), login: t('auth.signIn'), register: t('auth.createAccount') }[mode]);

    const form = h('form', {
      class: 'auth-form',
      onSubmit: async (event) => {
        event.preventDefault();
        error.hidden = true;
        submit.disabled = true;
        try {
          const body = { email: email.value, password: password.value };
          if (mode !== 'login') body.name = name.value;
          if (code) body.code = code.value;
          await post({ setup: '/auth/setup', login: '/auth/login', register: '/auth/register' }[mode], body);
          if (mode === 'setup') location.hash = '#/einrichten';  // guided first start (views/einrichten.js)
          onDone();
        } catch (err) {
          error.textContent = err.message;
          error.hidden = false;
          submit.disabled = false;
        }
      },
    },
    mode !== 'login' ? field(t('auth.name'), name) : null,
    field(t('auth.email'), email),
    field(t('auth.password'), password, mode === 'login' ? null : t('auth.passwordHint')),
    code ? field(t('setup.code'), code, t('setup.codeHelp')) : null,
    error, submit);

    const intro = {
      setup: [t('auth.welcome'), t('auth.setupIntro')],
      login: [t('auth.signIn'), t('auth.loginIntro', { company: status.company_name })],
      register: [t('auth.createAccount'), t('auth.registerIntro')],
      restore: [t('backup.restoreTitle'), t('backup.firstText')],
    }[mode];

    clear(root, h('div', { class: 'auth-wrap' },
      h('div', { class: 'auth-card glass' },
        h('div', { class: 'auth-brand' }, orb(72, 'float'), h('div', { class: 'wordmark' }, 'Ægis')),
        h('h1', {}, intro[0]), h('p', { class: 'muted' }, intro[1]),
        mode === 'restore' ? restoreForm({ first: true, onDone }) : form,
        status.setup_required
          ? h('button', { class: 'link', type: 'button', onClick: () => { mode = mode === 'restore' ? 'setup' : 'restore'; draw(); } },
            mode === 'restore' ? t('backup.firstBack') : t('backup.firstLink')) : null,
        mode === 'login' && status.allow_registration
          ? h('button', { class: 'link', type: 'button', onClick: () => { mode = 'register'; draw(); } }, t('auth.toRegister')) : null,
        mode === 'register'
          ? h('button', { class: 'link', type: 'button', onClick: () => { mode = 'login'; draw(); } }, t('auth.toLogin')) : null,
        h('p', { class: 'auth-foot' }, icon('lock', 14), window.aegisDesktop ? t('auth.footMac') : t('auth.footServer')),
        languageSwitch())));
    if (mode !== 'restore') (mode === 'login' ? email : name).focus();
  };
  draw();
}
