// Farbwelt wählen (Profil → Anzeige und „Startseite gestalten“ → Farben). Die Wahl gilt sofort und wird beim Server
// gespeichert, damit Mac, PC und iPhone gleich aussehen (aegis/farbwelt.py).
// i18n: all texts from the catalog
import { put } from './api.js';
import { applyFarbwelt, currentFarbwelt, FARBWELTEN } from './farben.js';
import { h, icon, modal, toast } from './ui.js';
import { t } from './i18n.js';

/** Kacheln mit Vorschau (Verlauf, Punkte, Name). onPick(key) nach dem Speichern. */
export function farbweltPicker({ onPick } = {}) {
  const grid = h('div', { class: 'farbwelt-grid', role: 'radiogroup', 'aria-label': t('colorpick.farbwelt') });
  const draw = () => {
    const now = currentFarbwelt();
    grid.replaceChildren(...Object.entries(FARBWELTEN).map(([key, world]) => h('button', {
      type: 'button', role: 'radio', 'aria-checked': String(key === now), class: `farbwelt ${key === now ? 'active' : ''}`, 'data-farbwelt': key,
      onClick: async () => {
        const before = currentFarbwelt();
        applyFarbwelt(key);
        draw();
        try { await put('/farbwelt', { farbwelt: key }); onPick?.(key); } catch (error) {
          applyFarbwelt(before); draw(); toast(error.message, 'error');
        }
      },
    },
    h('span', { class: 'farbwelt-swatch', style: { background: `linear-gradient(135deg, ${world.swatch.join(', ')})` } },
      key === now ? icon('check', 16) : null),
    h('strong', {}, world.label), h('small', {}, world.text))));
  };
  draw();
  return grid;
}

export function openFarbwelt() {
  modal({
    title: t('colorpick.farbwelt'),
    body: h('div', { class: 'farbwelt-dialog' },
      h('p', { class: 'muted' }, t('colorpick.akzentfarbeKnoepfeHintergrundlichterUnd')),
      farbweltPicker()),
    actions: [{ label: t('common.done'), kind: 'primary' }],
  });
}
