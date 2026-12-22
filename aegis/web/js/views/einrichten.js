// Guided first start (roadmap S2): name and language, then an AI, then the first question. Opens by itself after the first
// account was created and stays reachable under #/einrichten. Logic: aegis/einrichtung.py.
// i18n: all texts from the catalog
import { get, post, put } from '../api.js';
import { LANGUAGES, lang, locale, setLanguage, t } from '../i18n.js';
import { clear, field, h, icon, toast } from '../ui.js';

if (!document.getElementById('einrichten-css')) {
  document.head.append(h('link', { id: 'einrichten-css', rel: 'stylesheet', href: '/static/css/einrichten.css' }));
}

const STEPS = ['basics', 'ai', 'done'];
const QUESTIONS = ['askCan', 'askSearch', 'askTask'];
const gigabytes = (value) => `${(value / 1024 ** 3).toLocaleString(locale(), { minimumFractionDigits: 1, maximumFractionDigits: 1 })} GB`;
const KEEP = 'aegis-setup-step';  // switching the language rebuilds the page: stay on the same step

export async function renderEinrichten(main) {
  let data = await get('/einrichtung');
  let step = Math.min(Number(sessionStorage.getItem(KEEP)) || 0, STEPS.length - 1);
  let choice = data.ki.art || (data.lokal.installiert.length ? 'lokal' : 'schluessel');
  let provider = data.ki.anbieter || 'mistral';
  let timer = null;

  const page = h('div', { class: 'page setup' });
  const stop = () => { clearTimeout(timer); timer = null; };
  const go = (next) => {
    stop();
    step = next;
    try { sessionStorage.setItem(KEEP, String(step)); } catch { /* private mode */ }
    draw();
    main.scrollTo?.(0, 0);
    page.querySelector('.setup-step h2')?.focus();
  };
  const finish = async (href) => {
    try { await post('/einrichtung/fertig'); } catch { /* shows up again on the health page, nothing else is lost */ }
    try { sessionStorage.removeItem(KEEP); } catch { /* private mode */ }
    location.hash = href;
  };

  const heading = (title, text) => [h('h2', { tabindex: '-1' }, title), h('p', { class: 'muted' }, text)];
  const foot = (...buttons) => h('div', { class: 'setup-foot' }, step ? h('button', { class: 'btn', type: 'button', onClick: () => go(step - 1) }, t('setup.back')) : null, h('span', { class: 'grow' }), buttons);

  function basics() {
    const company = h('input', { type: 'text', name: 'company', maxlength: 80, value: data.firma, placeholder: t('setup.companyPlaceholder') });
    const next = h('button', { class: 'btn primary', type: 'submit' }, t('setup.next'));
    return h('form', {
      class: 'panel glass setup-step',
      onSubmit: async (event) => {
        event.preventDefault();
        next.disabled = true;
        try {
          if (company.value.trim() && company.value.trim() !== data.firma) {
            await put('/settings', { company_name: company.value.trim() });
            data.firma = company.value.trim();
            window.dispatchEvent(new CustomEvent('aegis:company', { detail: data.firma }));
          }
          go(1);
        } catch (error) { toast(error.message, 'error'); next.disabled = false; }
      },
    },
    heading(t('setup.basicsTitle'), t('setup.basicsText')),
    field(t('setup.company'), company, t('setup.companyHelp')),
    h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('setup.language')),
      h('div', { class: 'segmented', role: 'radiogroup', 'aria-label': t('setup.language') }, Object.entries(LANGUAGES).map(([code, { label }]) => h('button', {
        type: 'button', role: 'radio', 'aria-checked': String(code === lang()), class: code === lang() ? 'active' : '', lang: code,
        onClick: async () => {
          if (code === lang()) return;
          try { await put('/sprache', { sprache: code }); await setLanguage(code); } catch (error) { toast(error.message, 'error'); }
        },
      }, label)))),
    foot(next));
  }

  function keyForm() {
    const known = data.anbieter.find((item) => item.id === provider) || data.anbieter[0];
    const input = h('input', { type: 'password', name: 'key', autocomplete: 'off', spellcheck: 'false', placeholder: known.gesetzt ? t('setup.keySaved') : t('setup.keyPlaceholder') });
    return {
      body: [
        h('div', { class: 'segmented', role: 'radiogroup', 'aria-label': t('setup.provider') }, data.anbieter.map((item) => h('button', {
          type: 'button', role: 'radio', 'aria-checked': String(item.id === provider), class: item.id === provider ? 'active' : '', onClick: () => { provider = item.id; draw(); },
        }, item.name))),
        h('p', { class: 'muted small' }, t(`setup.provider.${provider}`)),
        field(t('setup.key'), input, t('setup.keyHelp')),
        known.url ? h('a', { class: 'link', href: known.url, target: '_blank', rel: 'noopener noreferrer' }, icon('external', 14), ` ${t('setup.getKey', { name: known.name })}`) : null],
      label: t('setup.checkKey'),
      send: () => ({ art: 'schluessel', anbieter: provider, schluessel: input.value.trim() }),
    };
  }

  function localForm() {
    const { lokal } = data;
    if (lokal.laedt?.status === 'laedt') {
      const share = lokal.laedt.gesamt ? lokal.laedt.geladen / lokal.laedt.gesamt : 0;
      return { body: [h('p', {}, t('setup.loading', { model: lokal.laedt.modell })),
        h('progress', { value: share, max: 1, 'aria-label': t('setup.loading', { model: lokal.laedt.modell }) }),
        h('p', { class: 'muted small' }, lokal.laedt.gesamt ? t('setup.loaded', { done: gigabytes(lokal.laedt.geladen), total: gigabytes(lokal.laedt.gesamt) }) : t('setup.loadStarts'), ' ', t('setup.loadGoesOn'))],
      skip: t('setup.next') };
    }
    if (!lokal.ollama) {
      return { body: [h('p', {}, t('setup.noOllama')),
        h('p', { class: 'muted small' }, t('setup.noOllamaHelp')),
        h('div', { class: 'row' }, h('a', { class: 'btn small', href: 'https://ollama.com/download', target: '_blank', rel: 'noopener noreferrer' }, icon('external', 14), t('setup.getOllama')),
          h('button', { class: 'btn small', type: 'button', onClick: async () => { data = await get('/einrichtung'); draw(); } }, icon('refresh', 14), t('setup.lookAgain')))] };
    }
    const best = lokal.empfehlung;
    const options = [...lokal.installiert.map((tag) => [tag, t('setup.installed', { model: tag })]),
      ...(best && !lokal.installiert.includes(best.tag) ? [[best.tag, t('setup.recommended', { model: best.name, size: best.size_gb.toLocaleString(locale()) })]] : [])];
    if (!options.length) return { body: [h('p', {}, t('setup.tooSmall'))] };
    const select = h('select', { name: 'model' }, options.map(([value, label]) => h('option', { value }, label)));
    return {
      body: [field(t('setup.model'), select, t('setup.modelHelp')), lokal.laedt?.fehler ? h('p', { class: 'form-error', role: 'alert' }, lokal.laedt.fehler) : null],
      label: t('setup.useModel'), send: () => ({ art: 'lokal', modell: select.value }) };
  }

  function ai() {
    const forms = { schluessel: keyForm, lokal: localForm, demo: () => ({ body: [h('p', { class: 'muted small' }, t('setup.demoHelp'))], label: t('setup.useDemo'), send: () => ({ art: 'demo' }) }) };
    const form = forms[choice]();
    const problem = h('p', { class: 'form-error', role: 'alert', hidden: true });
    const act = form.send ? h('button', { class: 'btn primary', type: 'submit' }, form.label) : null;
    const option = (id, glyph) => h('div', { class: `setup-option ${choice === id ? 'on' : ''}` },
      h('button', { type: 'button', role: 'radio', 'aria-checked': String(choice === id), 'data-choice': id, onClick: () => { choice = id; draw(); page.querySelector(`[data-choice="${id}"]`)?.focus(); } },
        h('span', { class: 'setup-glyph' }, icon(glyph, 20)),
        h('span', {}, h('strong', {}, t(`setup.${id}Title`)), h('span', { class: 'muted small' }, t(`setup.${id}Text`))),
        data.ki.art === id ? h('span', { class: 'setup-active' }, icon('check', 14), t('setup.active')) : null),
      choice === id ? h('div', { class: 'setup-detail' }, form.body) : null);
    return h('form', {
      class: 'panel glass setup-step',
      onSubmit: async (event) => {
        event.preventDefault();
        if (!form.send || act.disabled) return;
        problem.hidden = true;
        act.disabled = true;
        clear(act, h('span', { class: 'spinner' }), t('setup.checking'));
        try {
          data = await post('/einrichtung/ki', form.send());
          if (data.hinweis) toast(data.hinweis, 'error');
          if (data.lokal.laedt?.status === 'laedt') draw(); else go(2);
        } catch (error) {
          problem.textContent = error.message;
          problem.hidden = false;
          act.disabled = false;
          clear(act, form.label);
        }
      },
    },
    heading(t('setup.aiTitle'), t('setup.aiText')),
    h('div', { class: 'setup-options', role: 'radiogroup', 'aria-label': t('setup.aiTitle') }, option('schluessel', 'key'), option('lokal', 'cpu'), option('demo', 'play')),
    problem,
    foot(h('button', { class: 'btn', type: 'button', onClick: () => go(2) }, form.skip || (data.ki.art ? t('setup.keep') : t('setup.skip'))), act));
  }

  function done() {
    const loading = data.lokal.laedt?.status === 'laedt';
    const ask = (id) => h('button', {
      class: 'setup-ask', type: 'button',
      onClick: () => {
        try { sessionStorage.setItem('aegis-pending-prompt', JSON.stringify({ conversation: null, text: t(`setup.${id}`) })); } catch { /* then it is typed by hand */ }
        finish('#/chat');
      },
    }, icon('chat', 16), h('span', {}, t(`setup.${id}`)), icon('chevron', 14));
    const next = (href, glyph, id) => h('li', {}, h('a', { href, onClick: (event) => { event.preventDefault(); finish(href); } }, icon(glyph, 18),
      h('span', {}, h('strong', {}, t(`setup.${id}`)), h('span', { class: 'muted small' }, t(`setup.${id}Text`))), icon('chevron', 14)));
    const line = data.ki.art === 'demo' ? t('setup.withDemo') : data.ki.art ? t('setup.withAi', { name: data.ki.modell || data.ki.name })
      : loading ? t('setup.withLoading', { model: data.lokal.laedt.modell }) : t('setup.withoutAi');
    return h('section', { class: 'panel glass setup-step' },
      heading(data.ki.art ? t('setup.doneTitle') : loading ? t('setup.almostTitle') : t('setup.noAiTitle'), line),
      data.ki.art ? h('div', { class: 'setup-asks' }, h('h3', {}, t('setup.tryIt')), QUESTIONS.map(ask)) : null,
      h('h3', {}, t('setup.nextTitle')),
      h('ul', { class: 'setup-next' }, next('#/wissen', 'book', 'nextKnowledge'), next('#/einstellungen?tab=sicherung', 'archive', 'nextBackup'),
        next('#/einstellungen?tab=sprache', 'volume', 'nextVoice'), next('#/benutzer', 'users', 'nextPeople'), next('#/team', 'spark', 'nextTeam')),
      foot(h('button', { class: 'btn primary', type: 'button', onClick: () => finish('#/start') }, t('setup.finish'))));
  }

  // While a model loads, the bar moves and the page notices the end by itself
  const watch = () => {
    stop();
    if (data.lokal.laedt?.status !== 'laedt' || step === 0) return;
    timer = setTimeout(async () => {
      if (!page.isConnected) return;
      try {
        data = await get('/einrichtung');
        if (choice === 'lokal' && step === 1 && data.ki.art === 'lokal') { go(2); return; }
        draw();
      } catch { watch(); }
    }, 1500);
  };

  function draw() {
    clear(page,
      h('header', { class: 'page-head' }, h('div', {}, h('h1', {}, t('setup.title')), h('p', { class: 'muted' }, t('setup.intro')))),
      h('ol', { class: 'setup-steps', 'aria-label': t('setup.steps') }, STEPS.map((id, i) => h('li', { class: i < step ? 'past' : i === step ? 'now' : '', 'aria-current': i === step ? 'step' : null },
        h('span', { class: 'setup-no' }, i < step ? icon('check', 13) : String(i + 1)), h('span', {}, t(`setup.step.${id}`))))),
      [basics, ai, done][step]());
    watch();
  }

  draw();
  clear(main, page);
  return stop;
}
