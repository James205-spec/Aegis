// i18n: all texts from the catalog
// Search quality of one knowledge base (roadmap T7): test questions, measurement, training, before/after.
import { api, del, get, post } from '../api.js';
import { actionSheet, clear, confirmDialog, field, h, icon, relTime, toast, whenDropdownsClosed } from '../ui.js';
import { t } from '../i18n.js';
import { navigate } from '../app.js';
import { onLongPress } from '../native.js';

if (!document.getElementById('suchqualitaet-css')) {
  document.head.append(h('link', { id: 'suchqualitaet-css', rel: 'stylesheet', href: '/static/css/suchqualitaet.css' }));
}

const PLACES = [['recall_1', 'quality.place1'], ['recall_3', 'quality.place3'], ['recall_6', 'quality.place6']];
const SHOWN = 12;
const percent = (value) => `${Math.round(value * 100)} %`;
const bar = (value, cls = '') => h('i', { class: `sq-track ${cls}` }, h('i', { style: { width: `${value * 100}%` } }));

/** One row per place: a bar for now, or two of them for before/after. */
function bars(now, before = null) {
  return h('div', { class: 'sq-bars' }, PLACES.map(([key, label]) => h('div', { class: 'sq-bar-row' },
    h('span', { class: 'sq-label' }, t(label)),
    h('div', { class: 'sq-tracks' },
      before ? bar(before[key], 'old') : null,
      bar(now[key])),
    h('span', { class: 'sq-value' }, before ? h('small', {}, percent(before[key])) : null, h('b', {}, percent(now[key]))))));
}

export async function renderSearchQuality(main, kbId) {
  let data = await get(`/kb/${kbId}/quality`);
  let timer = null;
  let gone = false;
  let all = false;
  const url = (path) => `/kb/${kbId}/quality${path}`;
  const jobBox = h('div');
  const measureBox = h('section', { class: 'panel glass' });
  const trainBox = h('section', { class: 'panel glass' });
  const writeBox = h('div');
  const listBox = h('div');
  const running = () => !!data.job?.running;

  const act = (fn) => async (event) => {
    const button = event?.currentTarget;
    if (button) button.disabled = true;
    try { await fn(); } catch (error) { toast(error.message, 'error'); }
    if (button) button.disabled = false;
  };
  const start = (path, body) => act(async () => {
    data.job = (await post(url(path), body || {})).job;
    draw();
    watch();
  });

  function drawJob() {
    const job = data.job;
    if (!running()) { clear(jobBox); return; }
    const share = Math.round((100 * job.done) / Math.max(1, job.total));
    clear(jobBox, h('section', { class: 'panel glass sq-job', role: 'status' },
      h('div', {}, h('strong', {}, t(`quality.job.${job.phase}`)),
        h('small', { class: 'muted' }, job.kind === 'trainieren' ? `${share} %` : t('quality.jobProgress', { done: job.done, total: job.total })),
        bar(share / 100)),
      h('button', { class: 'btn small', type: 'button', onClick: act(() => post(url('/stop'))) }, icon('stop', 13), t('quality.stop'))));
  }

  function drawMeasure() {
    const m = data.measured;
    clear(measureBox, h('h2', {}, t('quality.measure')),
      m ? [bars(m), h('p', { class: 'field-help' }, t('quality.measuredAt', { n: m.n, when: relTime(m.at) }), ' · ', t('quality.scale')),
        (m.notes || []).map((note) => h('p', { class: 'field-help' }, note))]
        : h('p', { class: 'muted' }, t(data.kb.passages ? 'quality.notMeasured' : 'quality.empty')),
      data.counts.total ? h('button', { class: `btn ${m ? '' : 'primary'}`, type: 'button', disabled: running(), onClick: start('/measure') }, icon('target', 15), t('quality.measureNow')) : null);
  }

  function drawTrain() {
    const enough = data.counts.training >= data.needed.training && data.counts.test >= data.needed.test;
    const tuning = data.tuning;
    const report = tuning?.report;
    const toggle = h('input', { type: 'checkbox', checked: !!tuning?.active, 'aria-label': t('quality.use') });
    toggle.addEventListener('change', async () => {
      try {
        const now = await api(url('/tuning'), { method: 'PUT', body: { active: toggle.checked } });
        data.tuning = { ...now, fits: true };
        toast(t(now.active ? 'quality.on' : 'quality.off'));
      } catch (error) { toggle.checked = !toggle.checked; toast(error.message, 'error'); }
    });
    clear(trainBox, h('h2', {}, t('quality.train')),
      report?.after ? h('div', { class: 'sq-result' },
        h('p', { class: report.kept ? 'sq-good' : '' }, icon(report.kept ? 'check' : 'info', 16), h('span', {}, t(report.kept ? 'quality.kept' : 'quality.rejected', { better: report.better, worse: report.worse }))),
        h('div', { class: 'sq-legend' }, h('span', { class: 'old' }, t('quality.before')), h('span', {}, t('quality.after'))),
        bars(report.after, report.before),
        h('p', { class: 'field-help' }, t('quality.trainedAt', { when: relTime(tuning.created_at), n: report.training, test: report.after.n })),
        tuning.fits ? h('label', { class: 'switch-field' }, h('div', {}, h('strong', {}, t('quality.use')), h('small', { class: 'muted' }, t('quality.useHint'))),
          h('span', { class: 'switch' }, toggle, h('i'))) : h('p', { class: 'note' }, icon('info', 14), t('quality.otherModel')))
        : h('p', { class: 'muted' }, t('quality.trainText')),
      enough ? null : h('p', { class: 'field-help' }, t('quality.trainMissing', { ...data.needed, haveTraining: data.counts.training, haveTest: data.counts.test })),
      h('button', { class: `btn ${enough && !report ? 'primary' : ''}`, type: 'button', disabled: !enough || running(), onClick: start('/train') }, icon('spark', 15), t('quality.trainNow')));
  }

  // your own question: search, then tap the right passage
  const input = h('input', { type: 'search', placeholder: t('quality.ownPlaceholder'), 'aria-label': t('quality.own'), maxlength: 300, enterkeyhint: 'search' });
  const hits = h('div');
  const ownForm = h('form', {
    class: 'sq-own',
    onSubmit: async (event) => {
      event.preventDefault();
      const question = input.value.trim();
      if (!question) return;
      input.blur();
      try {
        const found = await post('/kb/search', { query: question, kb_ids: [kbId], top_k: 8 });
        clear(hits, found.hits.length ? h('ul', { class: 'sq-hits' }, found.hits.map((hit) => h('li', {}, h('button', {
          type: 'button',
          onClick: act(async () => {
            data = await post(url('/questions'), { question, chunk_id: hit.chunk_id });
            input.value = '';
            clear(hits);
            toast(t('quality.added'));
            draw();
          }),
        }, h('strong', {}, hit.title), h('span', {}, hit.text), h('em', {}, icon('check', 13), t('quality.pick'))))))
          : h('p', { class: 'muted' }, t('quality.noHits')));
      } catch (error) { toast(error.message, 'error'); }
    },
  }, input, h('button', { class: 'btn', type: 'submit' }, icon('search', 15), t('quality.search')));

  function drawWrite() {
    if (!data.kb.passages) { clear(writeBox); return; }
    if (!data.writers.length) {
      clear(writeBox, h('h3', {}, t('quality.write')), h('p', { class: 'muted' }, t('quality.noWriter'), ' ', data.kb.local ? t('quality.writeLocal') : ''),
        h('a', { class: 'btn', href: '#/lokal' }, t('quality.toLocal')));
      return;
    }
    const writer = h('select', {}, data.writers.map((w) => h('option', { value: w.id, selected: w.default }, w.label)));
    const count = h('select', {}, [50, 100, 200, 400].map((n) => h('option', { value: n, selected: n === 100 }, String(n))));
    clear(writeBox, h('h3', {}, t('quality.write')), h('p', { class: 'field-help' }, t(data.kb.local ? 'quality.writeLocal' : 'quality.writeText')),
      h('div', { class: 'sq-write' }, field(t('quality.writer'), writer), field(t('quality.count'), count),
        h('button', { class: `btn ${data.counts.total ? '' : 'primary'}`, type: 'button', disabled: running(), onClick: (event) => start('/generate', { count: Number(count.value), writer: writer.value })(event) }, icon('spark', 15), t('quality.writeNow'))));
  }

  function row(q) {
    const source = `#/quelle/${kbId}/${q.doc_id}?seite=${q.page}`;
    const remove = act(async () => { data = await del(url(`/questions/${q.id}`)); draw(); });
    const el = h('li', {}, h('a', { href: source, title: t('quality.showSource') }, h('strong', {}, q.question), h('small', {}, q.filename)),
      (data.measured?.missing || []).includes(q.id) ? h('span', { class: 'tag sq-missed' }, t('quality.missed')) : null,
      h('span', { class: 'tag' }, t(q.origin === 'hand' ? 'quality.byHand' : q.part === 'test' ? 'quality.partTest' : 'quality.partTraining')),
      h('button', { class: 'icon-btn sq-delete', type: 'button', title: t('common.delete'), onClick: remove }, icon('trash', 15)));
    onLongPress(el, () => actionSheet({
      title: q.question,
      actions: [{ label: t('quality.showSource'), icon: 'book', run: () => navigate(source) }, { label: t('common.delete'), icon: 'trash', danger: true, run: () => remove() }],
    }));
    return el;
  }

  function drawList() {
    const missing = new Set(data.measured?.missing || []);
    const rows = [...data.questions].sort((a, b) => missing.has(b.id) - missing.has(a.id) || (b.origin === 'hand') - (a.origin === 'hand'));
    const written = data.counts.total - data.counts.hand;
    clear(listBox, rows.length ? [
      h('ul', { class: 'sq-list' }, (all ? rows : rows.slice(0, SHOWN)).map(row)),
      h('div', { class: 'row' },
        rows.length > SHOWN && !all ? h('button', { class: 'btn small', type: 'button', onClick: () => { all = true; drawList(); } }, t('quality.showAll', { n: rows.length })) : null,
        written ? h('button', { class: 'btn small', type: 'button', disabled: running(), onClick: act(async () => {
          if (!await confirmDialog(t('quality.deleteAll'), t('quality.deleteAllText', { n: written }))) return;
          data = await del(url('/questions'));
          draw();
        }) }, icon('trash', 13), t('quality.deleteAll')) : null)] : h('p', { class: 'muted' }, t('quality.none')));
    clear(countLine, t('quality.counts', { training: data.counts.training, test: data.counts.test }));
  }

  const countLine = h('small');
  function draw() { drawJob(); drawMeasure(); drawTrain(); drawWrite(); drawList(); }

  // while something runs: only the small job state is fetched, the page again when it is finished
  function watch() {
    clearTimeout(timer);
    if (gone || !running()) return;
    timer = setTimeout(() => whenDropdownsClosed(async () => {
      if (gone) return;
      try {
        data.job = (await get(url('/job'))).job;
        if (running()) drawJob();
        else {
          const { job } = data;
          data = await get(url(''));
          draw();
          if (job?.error) toast(job.error, 'error');
          else if (job?.kind === 'fragen') toast(t('quality.doneQuestions', { n: job.result.added }));
          else if (job) toast(t(job.kind === 'messen' ? 'quality.doneMeasure' : 'quality.doneTrain'));
        }
      } catch { /* the next round tries again */ }
      watch();
    }), 1200);
  }

  draw();
  clear(main, h('div', { class: 'page sq' },
    h('a', { class: 'back', href: `#/wissen/${kbId}` }, icon('chevron', 14), data.kb.name),
    h('div', { class: 'page-head' }, h('div', {}, h('h1', {}, t('quality.title')), h('p', { class: 'muted' }, t('quality.intro', { name: data.kb.name })))),
    jobBox, h('div', { class: 'sq-top' }, measureBox, trainBox),
    h('section', { class: 'panel glass sq-questions' }, h('h2', {}, t('quality.questions'), ' ', countLine),
      data.kb.passages ? [h('h3', {}, t('quality.own')), ownForm, h('p', { class: 'field-help' }, t('quality.ownHelp')), hits] : null, writeBox, listBox)));
  watch();
  return () => { gone = true; clearTimeout(timer); };
}
