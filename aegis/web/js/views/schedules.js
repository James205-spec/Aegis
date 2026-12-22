// Geplante Aufträge: Ægis erledigt wiederkehrende Arbeit selbstständig.
// i18n: all texts from the catalog
import { del, get, patch, post } from '../api.js';
import { clear, confirmDialog, field, h, icon, modal, relTime, toast, whenLabel, whenDropdownsClosed } from '../ui.js';
import { lazy, t } from '../i18n.js';

const RHYTHMS = lazy(() => [['werktags', t('jobs.montagBisFreitag')], ['taeglich', t('jobs.taeglich')], ['woechentlich', t('jobs.woechentlich')],
  ['monatlich', t('jobs.monatlich')], ['einmalig', t('jobs.einmalig')]]);
const WEEKDAYS = lazy(() => [t('jobs.montag'), t('jobs.dienstag'), t('jobs.mittwoch'), t('jobs.donnerstag'), t('jobs.freitag'), t('jobs.samstag'), t('jobs.sonntag')]);
const TEMPLATES = lazy(() => [
  { icon: 'sunrise', title: t('jobs.tagesbriefing'), text: t('jobs.jedenWerktagUm8'), rhythm: 'werktags', time: '08:00',
    prompt: t('jobs.prompt.briefing') },
  { icon: 'tasks', title: t('jobs.wochenrueckblick'), text: t('jobs.freitagsUm16Uhr'), rhythm: 'woechentlich', time: '16:00', weekday: 4,
    prompt: t('jobs.prompt.week') },
  { icon: 'globe', title: t('jobs.branchenNews'), text: t('jobs.montagsUm9Uhr'), rhythm: 'woechentlich', time: '09:00', weekday: 0,
    prompt: t('jobs.prompt.news') },
]);

export async function renderSchedules(main, query) {
  const page = h('div', { class: 'page' });
  clear(main, page);
  let polling = 0;

  function form(preset = {}) {
    const title = h('input', { type: 'text', value: preset.title || '', placeholder: t('jobs.zBTagesbriefing'), maxlength: 80 });
    const prompt = h('textarea', { rows: 4, placeholder: t('jobs.wasSollGisTun') }, preset.prompt || '');
    const rhythm = h('select', {}, RHYTHMS.map(([id, label]) => h('option', { value: id, selected: id === (preset.rhythm || 'werktags') }, label)));
    const time = h('input', { type: 'time', value: preset.time || '08:00', required: true });
    const weekday = h('select', {}, WEEKDAYS.map((label, index) => h('option', { value: index, selected: index === (preset.weekday ?? 0) }, label)));
    const day = h('select', {}, Array.from({ length: 31 }, (_, index) => h('option', { value: index + 1 }, `${index + 1}.`)));
    const date = h('input', { type: 'date' });
    const weekdayField = field(t('jobs.wochentag'), weekday);
    const dayField = field(t('jobs.tagImMonat'), day, t('jobs.gibtEsDenTag'));
    const dateField = field(t('jobs.datum'), date);
    const sync = () => {
      weekdayField.hidden = rhythm.value !== 'woechentlich';
      dayField.hidden = rhythm.value !== 'monatlich';
      dateField.hidden = rhythm.value !== 'einmalig';
    };
    rhythm.addEventListener('change', sync);
    sync();
    modal({
      title: t('jobs.neuerAuftrag'), wide: true,
      body: h('div', { class: 'form' },
        field(t('jobs.auftrag'), prompt, t('jobs.gisFuehrtIhnMit')),
        field(t('jobs.name'), title, t('jobs.leerLassenDannWaehlt')),
        h('div', { class: 'form-row' }, field(t('jobs.rhythmus'), rhythm), field(t('jobs.uhrzeit'), time)),
        weekdayField, dayField, dateField,
        h('p', { class: 'note' }, icon('info', 14), t('jobs.dasErgebnisLandetIn'))),
      actions: [{ label: t('common.cancel') }, {
        label: t('jobs.auftragAnlegen'), kind: 'primary',
        run: async () => {
          const body = { title: title.value, prompt: prompt.value, rhythm: rhythm.value, time: time.value };
          if (rhythm.value === 'woechentlich') body.weekday = Number(weekday.value);
          if (rhythm.value === 'monatlich') body.day = Number(day.value);
          if (rhythm.value === 'einmalig') body.date = date.value;
          await post('/schedules', body);
          toast(t('jobs.auftragAngelegt'));
          draw();
        },
      }],
    });
    prompt.focus();
  }

  /** Nach „Jetzt ausführen“ kurz nachsehen, bis das Ergebnis da ist. */
  function watch(plan) {
    const started = Date.now();
    clearInterval(polling);
    polling = setInterval(async () => {
      if (!page.isConnected || Date.now() - started > 90000) { clearInterval(polling); return; }
      const fresh = (await get('/schedules').catch(() => [])).find((item) => item.id === plan.id);
      if (fresh && fresh.last_run !== plan.last_run) {
        clearInterval(polling);
        toast(fresh.last_status === 'ok' ? t('jobs.istErledigt', { title: plan.title }) : t('jobs.istFehlgeschlagen', { title: plan.title }), fresh.last_status === 'ok' ? 'info' : 'error');
        window.dispatchEvent(new Event('aegis:refresh'));
        whenDropdownsClosed(draw);
      }
    }, 1500);
  }

  function card(plan) {
    const runBtn = h('button', {
      class: 'btn', type: 'button',
      onClick: async () => {
        try {
          await post(`/schedules/${plan.id}/run`);
          clear(runBtn, h('span', { class: 'spinner' }), t('jobs.laeuft'));
          runBtn.disabled = true;
          watch(plan);
        } catch (error) { toast(error.message, 'error'); }
      },
    }, icon('play', 14), t('jobs.jetztAusfuehren'));
    return h('section', { class: `panel glass plan ${plan.enabled ? '' : 'off'}` },
      h('header', {},
        h('span', { class: 'kb-icon' }, icon('clock', 20)),
        h('div', { class: 'plan-head' }, h('h3', {}, plan.title), h('p', { class: 'muted' }, plan.description)),
        h('label', { class: 'switch', title: plan.enabled ? t('jobs.aktiv') : t('jobs.pausiert') },
          h('input', {
            type: 'checkbox', checked: plan.enabled, 'aria-label': t('jobs.enableName', { title: plan.title }),
            onChange: async (event) => {
              try { await patch(`/schedules/${plan.id}`, { enabled: event.target.checked }); toast(event.target.checked ? t('jobs.auftragAktiviert') : t('jobs.auftragPausiert')); } catch (error) { toast(error.message, 'error'); }
              draw();
            },
          }), h('i'))),
      h('blockquote', { class: 'plan-prompt' }, plan.prompt),
      h('div', { class: 'stats' },
        h('span', {}, icon('clock', 13), t('jobs.naechsterLauf'), h('b', {}, plan.enabled && plan.next_run ? whenLabel(plan.next_run) : t('jobs.paused'))),
        plan.last_run ? h('span', {}, t('jobs.zuletzt'), h('b', {}, relTime(plan.last_run)), ' ',
          h('span', { class: `badge ${plan.last_status === 'ok' ? 'ok' : 'failed'}` }, plan.last_status === 'ok' ? t('jobs.lastDone') : t('jobs.lastFailed'))) : h('span', {}, t('jobs.nochNieGelaufen'))),
      h('div', { class: 'row' }, runBtn,
        plan.conversation_id ? h('a', { class: 'btn', href: `#/chat/${plan.conversation_id}` }, icon('chat', 14), t('jobs.ergebnisseAnsehen')) : null,
        h('span', { class: 'grow' }),
        h('button', {
          class: 'icon-btn', type: 'button', title: t('jobs.auftragLoeschen'),
          onClick: async () => {
            if (!await confirmDialog(t('jobs.auftragLoeschen2'), t('jobs.wirdNichtMehrAusgefuehrt', { title: plan.title }))) return;
            try { await del(`/schedules/${plan.id}`); toast(t('jobs.auftragGeloescht')); } catch (error) { toast(error.message, 'error'); }
            draw();
          },
        }, icon('trash', 16))));
  }

  async function draw() {
    const plans = await get('/schedules');
    clear(page,
      h('header', { class: 'page-head' },
        h('div', {}, h('h1', {}, t('jobs.auftraege')), h('p', { class: 'muted' }, t('jobs.gisErledigtWiederkehrendeArbeit'))),
        h('button', { class: 'btn primary', type: 'button', onClick: () => form() }, icon('plus', 16), t('jobs.neuerAuftrag'))),
      plans.length ? h('div', { class: 'plan-list' }, plans.map(card)) : null,
      h('h2', { class: 'section-title' }, plans.length ? t('jobs.vorlagen') : t('jobs.mitEinerVorlageStarten')),
      h('div', { class: 'card-grid' }, TEMPLATES.map((template) => h('button', { class: 'card glass', type: 'button', onClick: () => form(template) },
        h('div', { class: 'kb-icon' }, icon(template.icon, 20)), h('h3', {}, template.title), h('p', { class: 'muted' }, template.text)))));
  }

  await draw();
  if (query?.get('neu')) {
    history.replaceState(null, '', '#/auftraege');
    form();
  }
}
