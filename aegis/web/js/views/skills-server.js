// Server-Skills (0.74.0): Server + hinterlegte Befehle, Probelauf, freier Terminal-Skill – als Blätter über der Skills-Seite.
// i18n: all texts from the catalog
import { del, get, post, put } from '../api.js';
import { clear, confirmDialog, field, h, icon, modal, toast } from '../ui.js';
import { openHostForm } from './terminal.js';
import { t } from '../i18n.js';

// --- Server-Skills (2026-12-10): Server + Befehle, der Agent darf genau diese ausführen ------------------
export async function serverSkillForm(skill, reload) {
  let hosts = await get('/terminal/server').catch(() => []);
  const config = skill?.config || {};
  const name = h('input', { type: 'text', name: 'name', value: skill?.name || '', required: true, placeholder: t('sskill.zBWebserverNeu') });
  const description = h('input', { type: 'text', name: 'description', value: skill?.description || '', required: true, placeholder: t('sskill.wannSollGisDiesen') });
  const server = h('select', { name: 'host' });
  const fillHosts = (selected) => clear(server,
    h('option', { value: '' }, hosts.length ? t('sskill.serverWaehlen') : t('sskill.nochKeinServerGespeichert')),
    hosts.map((x) => h('option', { value: x.id, selected: x.id === selected }, `${x.name} · ${x.target}${x.has_password ? '' : t('sskill.ohnePasswort')}`)));
  fillHosts(config.host_id || '');
  const newHost = h('button', { type: 'button', class: 'btn small ghost', onClick: () => openHostForm(null, async (saved) => { hosts = await get('/terminal/server'); fillHosts(saved.id); }) }, icon('plus', 14), t('sskill.neuerServer'));
  const editHostBtn = h('button', { type: 'button', class: 'btn small ghost', onClick: () => {
    const host = hosts.find((x) => x.id === server.value);
    if (!host) { toast(t('sskill.erstEinenServerWaehlen'), 'error'); return; }
    openHostForm(host, async () => { hosts = await get('/terminal/server'); fillHosts(host.id); });
  } }, icon('edit', 14), t('sskill.serverBearbeiten'));
  const commands = h('textarea', { name: 'commands', rows: 6, class: 'mono', spellcheck: 'false', autocapitalize: 'off',
    placeholder: 'sudo systemctl restart nginx\nsystemctl status nginx --no-pager' }, (config.commands || []).join('\n'));
  const mode = h('select', { name: 'mode' }, h('option', { value: 'alle', selected: config.mode !== 'auswahl' }, t('sskill.immerAlleBefehleNacheinander')),
    h('option', { value: 'auswahl', selected: config.mode === 'auswahl' }, t('sskill.gisDarfEinzelneBefehle')));
  const stop = h('input', { type: 'checkbox', checked: config.stop_on_error !== false });
  const everyone = h('input', { type: 'checkbox', checked: !!config.everyone });
  const timeout = h('input', { type: 'number', min: 5, max: 1800, value: config.timeout || 120, inputmode: 'numeric' });
  const notes = h('textarea', { rows: 3, placeholder: t('sskill.optionalHinweiseFuerGis') }, skill?.instructions || '');
  const enabled = h('input', { type: 'checkbox', checked: skill ? !!skill.enabled : true });
  const body = () => ({ name: name.value, description: description.value, instructions: notes.value, icon: skill?.icon || 'server', enabled: enabled.checked, kind: 'server',
    config: { host_id: server.value, commands: commands.value.split('\n'), mode: mode.value, stop_on_error: stop.checked, everyone: everyone.checked, timeout: Number(timeout.value || 120) } });
  const form = h('div', { class: 'form server-skill-form' },
    field(t('sskill.name'), name), field(t('sskill.kurzbeschreibung'), description, t('sskill.stehtImSystempromptDaran')),
    h('div', { class: 'field' }, h('span', { class: 'field-label' }, t('sskill.server')), server, h('div', { class: 'row-actions' }, newHost, editHostBtn),
      h('span', { class: 'field-help' }, t('sskill.anmeldungMitBenutzerUnd'))),
    field(t('sskill.befehle'), commands, t('sskill.einBefehlJeZeile')),
    field(t('sskill.ablauf'), mode),
    h('div', { class: 'skill-form-row' }, field(t('sskill.zeitlimitJeBefehlSekunden'), timeout), h('span')),
    h('label', { class: 'check-row' }, stop, h('span', {}, h('strong', {}, t('sskill.beiEinemFehlerAnhalten')), h('small', { class: 'muted' }, t('sskill.folgendeBefehleLaufenDann')))),
    h('label', { class: 'check-row' }, everyone, h('span', {}, h('strong', {}, t('sskill.auchMitarbeiterDuerfenIhn')), h('small', { class: 'muted' }, t('sskill.sonstNurAdmins')))),
    field(t('sskill.hinweiseFuerGis'), notes),
    h('label', { class: 'check-row' }, enabled, h('span', {}, h('strong', {}, t('sskill.aktiv')))));
  modal({
    title: skill ? t('sskill.serverSkillBearbeiten') : t('sskill.neuerServerSkill'), wide: true, body: form,
    actions: [
      skill ? { label: t('common.delete'), kind: 'danger', run: async () => { if (!await confirmDialog(t('sskill.skillLoeschen'), t('sskill.wirdGeloeschtDerServer', { name: skill.name }))) return false; await del(`/skills/${skill.id}`); reload(); return true; } } : null,
      skill ? { label: t('sskill.jetztTesten'), run: async () => { const saved = await put(`/skills/${skill.id}`, body()); await tryServerSkill(saved); reload(); return false; } } : null,
      { label: t('common.cancel') },
      { label: t('common.save'), kind: 'primary', run: async () => {
        const saved = skill ? await put(`/skills/${skill.id}`, body()) : await post('/skills', body());
        toast(t('sskill.serverSkillGespeichertIm', { slug: saved.slug }));
        reload();
      } }].filter(Boolean),
  });
}

async function tryServerSkill(skill) {
  const names = [...new Set(((skill.config?.commands) || []).flatMap((c) => [...c.matchAll(/\{([a-z_][a-z0-9_]{0,30})\}/g)].map((m) => m[1])))];
  const inputs = Object.fromEntries(names.map((n) => [n, h('input', { type: 'text', placeholder: n, autocapitalize: 'off', spellcheck: 'false' })]));
  const out = h('pre', { class: 'skill-run-out' }, names.length ? t('sskill.werteEintragenUndStarten') : t('sskill.laeuft'));
  const run = async () => {
    out.textContent = `$ ssh ${skill.server?.target || ''}\n…`;
    try {
      const values = Object.fromEntries(Object.entries(inputs).map(([k, el]) => [k, el.value.trim()]));
      const result = await post(`/skills/${skill.id}/probelauf`, { values });
      out.textContent = result.schritte.map((r) => `$ ${r.befehl}\n${(r.ausgabe || '').trimEnd()}${r.fehler ? `\n! ${r.fehler}` : ''}\n→ Exit ${r.exit} · ${r.dauer_s} s`).join('\n\n')
        + (result.nicht_ausgefuehrt.length ? t('sskill.nichtAusgefuehrtNachFehler', { nicht_ausgefuehrt: result.nicht_ausgefuehrt.join(', ') }) : '');
      out.classList.toggle('ok', result.erfolgreich); out.classList.toggle('bad', !result.erfolgreich);
    } catch (error) { out.textContent = `✖ ${error.message}`; out.classList.add('bad'); }
    return false;
  };
  modal({ title: t('sskill.test', { name: skill.name }), wide: true,
    body: h('div', { class: 'form' }, h('p', { class: 'muted' }, t('sskill.fuehrtDieHinterlegtenBefehle', { v1: skill.server?.name || t('sskill.demServer') })),
      names.map((n) => field(t('sskill.wertFuer', { n }), inputs[n])), out),
    actions: [{ label: t('common.close') }, { label: names.length ? t('sskill.starten') : t('sskill.nochEinmal'), kind: 'primary', run }] });
  if (!names.length) run();
}

export function terminalSkillForm(skill, reload) {
  const config = skill.config || {};
  const enabled = h('input', { type: 'checkbox', checked: !!skill.enabled });
  const confirmEach = h('input', { type: 'checkbox', checked: config.confirm !== false });
  const timeout = h('input', { type: 'number', min: 5, max: 1800, value: config.timeout || 120, inputmode: 'numeric' });
  const instructions = h('textarea', { rows: 8 }, skill.instructions || '');
  modal({
    title: skill.name, wide: true,
    body: h('div', { class: 'form' },
      h('p', { class: 'note' }, icon('alert', 14), t('sskill.mitDiesemSkillDarf')),
      h('label', { class: 'check-row' }, enabled, h('span', {}, h('strong', {}, t('sskill.eingeschaltet')))),
      h('label', { class: 'check-row' }, confirmEach, h('span', {}, h('strong', {}, t('sskill.vorJedemBefehlNachfragen')), h('small', { class: 'muted' }, t('sskill.gisWartetAufDein')))),
      h('div', { class: 'skill-form-row' }, field(t('sskill.zeitlimitJeBefehlSekunden'), timeout), h('span')),
      field(t('sskill.anleitung'), instructions, t('sskill.wieGisMitServern'))),
    actions: [{ label: t('common.cancel') }, { label: t('common.save'), kind: 'primary', run: async () => {
      await put(`/skills/${skill.id}`, { name: skill.name, description: skill.description, instructions: instructions.value, icon: skill.icon, enabled: enabled.checked, config: { confirm: confirmEach.checked, timeout: Number(timeout.value || 120) } });
      toast(enabled.checked ? t('sskill.freieServerBefehleSind') : t('sskill.freieServerBefehleSind2'));
      reload();
    } }],
  });
}
