// Local voice (roadmap A2): Piper reads answers aloud on this device. Panel in Settings → Voice; logic: aegis/stimme_lokal.py.
// i18n: all texts from the catalog
import { get, post } from '../api.js';
import { t } from '../i18n.js';
import { clear, confirmDialog, h, icon, toast, whenDropdownsClosed } from '../ui.js';
import { speaker } from '../voice.js';

const SPEEDS = [0.8, 0.9, 1, 1.15, 1.3, 1.5];

/** ``onSwitch``: the provider was changed here, the rest of the settings page is out of date. */
export function localVoicePanel({ onSwitch = () => {} } = {}) {
  const body = h('div', { class: 'voice-local' });
  let data = null;
  let timer = null;

  const send = async (path, payload) => {
    const before = data.aktiv;
    try { data = await post(path, payload); draw(); if (data.aktiv !== before) onSwitch(); } catch (error) { toast(error.message, 'error'); }
  };
  const nameOf = (voice) => `${voice.name} – ${t(`voiceLocal.lang.${voice.sprache}`)}, ${t(`voiceLocal.gender.${voice.geschlecht}`)}${voice.gut ? `, ${t('voiceLocal.high')}` : ''}${voice.da ? '' : ` (${t('voiceLocal.toLoad', { mb: voice.mb })})`}`;

  function draw() {
    clearTimeout(timer);
    const job = data.auftrag;
    const loading = job?.state === 'laedt';
    const chosen = data.stimmen.find((voice) => voice.id === data.stimme);
    const listen = h('button', { class: 'btn', type: 'button', disabled: !data.bereit || loading }, icon('volume', 15), t('voiceLocal.listen'));
    listen.addEventListener('click', async () => {
      speaker.unlock();
      listen.disabled = true;
      try { await speaker.say(t(chosen.sprache === 'en' ? 'voiceLocal.sampleEn' : 'voiceLocal.sampleDe')); } catch (error) { toast(error.message, 'error'); }
      listen.disabled = false;
    });
    clear(body,
      h('p', { class: data.aktiv && data.bereit ? 'ok-line' : 'muted', role: 'status' }, icon(data.aktiv && data.bereit ? 'check' : 'info', 14),
        loading ? t(`voiceLocal.step.${job.schritt}`) : data.aktiv && data.bereit ? t('voiceLocal.inUse') : data.bereit ? t('voiceLocal.ready') : t('voiceLocal.none')),
      loading ? h('progress', { max: 100, value: job.prozent ?? null, 'aria-label': t(`voiceLocal.step.${job.schritt}`) }) : null,
      job?.state === 'fehler' ? h('p', { class: 'form-error', role: 'alert' }, icon('alert', 14), job.fehler) : null,
      h('div', { class: 'form-row' },
        h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('voiceLocal.voice')),
          h('select', { name: 'local-voice', disabled: loading, onChange: (event) => send('/voice/lokal', { stimme: event.target.value }) },
            data.stimmen.map((voice) => h('option', { value: voice.id, selected: voice.id === data.stimme }, nameOf(voice))))),
        h('label', { class: 'field' }, h('span', { class: 'field-label' }, t('voiceLocal.speed')),
          h('select', { name: 'local-speed', disabled: loading, onChange: (event) => send('/voice/lokal', { tempo: Number(event.target.value) }) },
            [...new Set([...SPEEDS, data.tempo])].sort((a, b) => a - b).map((speed) => h('option', { value: String(speed), selected: speed === data.tempo }, speed === 1 ? t('voiceLocal.normal') : `${Math.round(speed * 100)} %`))))),
      h('div', { class: 'row' },
        data.aktiv && (data.bereit || loading) ? null : h('button', { class: 'btn primary', type: 'button', disabled: loading, onClick: () => send('/voice/lokal', { verwenden: true }) },
          icon(data.bereit ? 'check' : 'download', 15), data.bereit ? t('voiceLocal.use') : t('voiceLocal.load')),
        listen,
        data.stimmen.some((voice) => voice.da) && !loading ? h('button', {
          class: 'btn', type: 'button',
          onClick: async () => { if (await confirmDialog(t('voiceLocal.title'), t('voiceLocal.removeText'), t('voiceLocal.remove'))) send('/voice/lokal/entfernen', {}); },
        }, icon('trash', 15), t('voiceLocal.remove')) : null),
      h('p', { class: 'muted small' }, t('voiceLocal.licence', { licence: chosen?.lizenz || '' })));
    if (loading) timer = setTimeout(refresh, 1500);
  }

  async function refresh() {
    if (!body.isConnected && data) return;
    try { const fresh = await get('/voice/lokal'); whenDropdownsClosed(() => { data = fresh; draw(); }); } catch { if (data) timer = setTimeout(refresh, 5000); }
  }
  refresh();
  return h('section', { class: 'panel glass', id: 'local-voice' }, h('h3', {}, t('voiceLocal.title')), h('p', { class: 'muted' }, t('voiceLocal.intro')), body);
}
