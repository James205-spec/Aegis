// Einstellungen → KI-Rechner (nur in der Ægis-App auf einem Windows-PC, seit 0.40.0):
// Der KI-Rechner ist in die App eingebaut – kein eigenes Programm mehr. Hier schaltet man ihn ein oder aus,
// legt fest, ob Ægis beim Anmelden ohne Fenster startet (dann rechnet der PC auch bei geschlossener App für Mac, Pi
// und iPhone), und startet oder installiert Ollama. Seit 0.43.0 läuft Ægis mit eingeschaltetem KI-Rechner nach dem
// Schließen des Fensters im Hintergrund weiter und ist über den Pi für alle Geräte sichtbar (Rechner-Verbund).
// i18n: all texts from the catalog
import { get, post, put } from '../api.js';
import { clear, h, icon, toast, whenDropdownsClosed } from '../ui.js';
import { t } from '../i18n.js';

export const loadOwnRechner = () => get('/lokal/dieser-pc').catch(() => ({ available: false }));

function switchRow(label, help, checked, onChange, disabled = false) {
  return h('div', { class: 'field switch-field' },
    h('div', {}, h('span', { class: 'field-label' }, label), h('span', { class: 'field-help' }, help)),
    h('label', { class: 'switch' }, h('input', { type: 'checkbox', checked, disabled, onChange: (e) => onChange(e.target.checked) }), h('i')));
}

function stateLine(s) {
  if (!s.enabled) return ['off', 'alert', t('aipc.ausDieserPCRechnet')];
  if (!s.running) return ['warn', 'alert', t('aipc.eingeschaltetAntwortetAberNicht')];
  if (!s.ollama.installed) return ['warn', 'alert', t('aipc.laeuftOllamaFehltAber')];
  if (!s.ollama.online) return ['warn', 'alert', t('aipc.laeuftOllamaIstInstalliert')];
  return ['ok', 'check', s.paired_as ? t('aipc.laeuftUndIstGekoppelt', { paired_as: s.paired_as }) : t('aipc.laeuft')];
}

function verbundText(v) {
  if (!v || !v.paired) return t('aipc.nichtMitEinemPi');
  if (!v.share) return t('aipc.abgeglichenRechnetAberNicht');
  if (!v.connected) return t('aipc.verbindungZumPiWird');
  const others = (v.devices || []).map((d) => d.name);
  return others.length ? t('aipc.verbundenSichtbarFuerAlle', { others: others.join(', ') }) : t('aipc.verbundenSichtbarFuerAlle2');
}

export async function renderKiRechnerTab(content, initial) {
  let s = initial || await loadOwnRechner();
  let busy = false;
  const box = h('div', { class: 'kr-tab' });
  content.append(box);

  async function change(data, message) {
    busy = true; draw();
    try {
      s = await put('/lokal/dieser-pc', data);
      if (message) toast(s.ok === false ? t('aipc.gespeichertDerKIRechner') : message, s.ok === false ? 'error' : 'info');
    } catch (error) { toast(error.message, 'error'); }
    busy = false; draw();
  }

  async function ollama(aktion) {
    try {
      await post('/lokal/dieser-pc/aktion', { aktion: `ollama-${aktion}` });
      toast(aktion === 'installieren' ? t('aipc.derOllamaInstallerWird') : t('aipc.ollamaWirdGestartet'));
      setTimeout(() => whenDropdownsClosed(async () => { s = await loadOwnRechner(); draw(); }), aktion === 'installieren' ? 15000 : 3000);
    } catch (error) { toast(error.message, 'error'); }
  }

  async function newCode() {
    try {
      const res = await post('/lokal/dieser-pc/aktion', { aktion: 'code' });
      s = { ...s, pairing: { code: res.code, seconds: res.seconds } };
      draw();
    } catch (error) { toast(error.message, 'error'); }
  }

  function pairPanel() {
    const address = (s.addresses || [])[0];
    return h('section', { class: 'panel glass' }, h('h3', {}, t('aipc.macPiOderIPhone')),
      h('p', { class: 'muted' }, t('aipc.aufDemMacUnter')),
      h('dl', { class: 'facts wide' },
        h('dt', {}, t('aipc.adresse')), h('dd', {}, address ? (s.addresses || []).map((a) => h('code', { class: 'kr-addr' }, a.ip, a.tailscale ? ' (Tailscale)' : '')) : t('aipc.keineImEigenenNetz')),
        h('dt', {}, t('aipc.kopplungscode')), h('dd', {}, s.pairing?.code
          ? h('span', {}, h('code', { class: 'kr-code' }, s.pairing.code), h('span', { class: 'muted small' }, t('aipc.giltNochMinutenEinmal', { max: Math.max(1, Math.round(s.pairing.seconds / 60)) })))
          : h('button', { class: 'btn small', type: 'button', onClick: newCode }, icon('key', 13), t('aipc.codeAnzeigen')))));
  }

  function draw() {
    const [kind, iconName, text] = stateLine(s);
    const restart = h('button', { class: 'btn small', type: 'button', disabled: busy, onClick: async () => {
      await change({ enabled: false });
      await change({ enabled: true }, t('aipc.derKIRechnerWurde'));
    } }, icon('refresh', 14), t('aipc.neuStarten'));
    clear(box,
      h('section', { class: 'panel glass kr-panel' },
        h('div', { class: 'kr-head' },
          h('span', { class: `sync-dot ${kind}` }, busy ? h('span', { class: 'spinner' }) : icon(iconName, 14)),
          h('div', { class: 'grow' }, h('h3', {}, t('aipc.kiRechnerAufDiesem')), h('p', { class: 'muted' }, text)),
          s.enabled ? restart : null),
        h('div', { class: 'form' },
          switchRow(t('aipc.kiRechnerEinschalten'),
            t('aipc.derPCRechnetMit'),
            s.enabled, (on) => change({ enabled: on }, on ? t('aipc.derKIRechnerIst') : t('aipc.derKIRechnerIst2')), busy),
          switchRow(t('aipc.beimAnmeldenAnWindows'),
            t('aipc.gisStartetBeimAnmelden'),
            s.autostart, (on) => change({ autostart: on }, on ? t('aipc.startetAbJetztBeim') : t('aipc.startetNichtMehrBeim')), busy || !s.enabled))),
      s.running ? h('section', { class: 'panel glass' }, h('h3', {}, t('aipc.dieserPC')),
        h('dl', { class: 'facts wide' },
          h('dt', {}, t('aipc.hardware')), h('dd', {}, s.hardware || '–'),
          h('dt', {}, t('aipc.ollama')), h('dd', {}, s.ollama.online ? t('aipc.laeuft2', { v1: s.ollama.version ? ` (Version ${s.ollama.version})` : '' }) : s.ollama.installed ? t('aipc.installiertAberAus') : t('aipc.nichtInstalliert'),
            !s.ollama.installed ? h('button', { class: 'btn small primary kr-ollama', type: 'button', onClick: () => ollama('installieren') }, icon('download', 13), t('aipc.ollamaInstallieren'))
              : !s.ollama.online ? h('button', { class: 'btn small kr-ollama', type: 'button', onClick: () => ollama('starten') }, icon('play', 13), t('aipc.ollamaStarten')) : null),
          h('dt', {}, t('aipc.feintuning')), h('dd', {}, s.training.can_train ? (s.training.ready ? t('aipc.bereitPyTorchMitCUDA') : t('aipc.moeglichDieTrainingswerkzeugeRichtet')) : (s.training.reason || t('aipc.nichtMoeglich'))),
          h('dt', {}, t('aipc.ueberDenPi')), h('dd', {}, verbundText(s.verbund)),
          h('dt', {}, t('aipc.gekoppelt')), h('dd', {}, s.clients ? t('aipc.dieserPCMacPi', { clients: s.clients, v2: s.clients === 1 ? t('aipc.geraet') : t('aipc.geraete') }) : t('aipc.nochKeinGeraet')),
          h('dt', {}, t('aipc.version')), h('dd', {}, s.version || '–'))) : null,
      s.running ? pairPanel() : null,
      s.separate ? h('p', { class: 'note' }, icon('alert', 14), t('aipc.dasFruehereEigeneProgramm')) : null,
      h('p', { class: 'note' }, icon('shield', 14), t('aipc.andereGeraeteErreichenDen')));
  }
  draw();
  if (initial) { s = await loadOwnRechner(); if (s.available) draw(); }  // frisch nachsehen (z. B. nach einem Tabwechsel)
}
