// i18n: all texts from the catalog
import { lazy, t } from './i18n.js';
// Farbwelten der ganzen Oberfläche und Farben einzelner Diagramme (aegis/farbwelt.py, aegis/dashboard.py).
// Eine Farbwelt ersetzt Akzentfarbe, Verlauf (Knöpfe, eigene Nachrichten, Logo), die Lichter im Hintergrund und die
// ersten Diagrammfarben – getrennt für hell und dunkel, damit Text auf Akzent und Verlauf lesbar bleibt (Akzent hell
// mind. 4,5 : 1 auf dem hellen Grund, weiße Schrift auf dem Verlauf). Angewandt als eigenes <style>, das dieselben
// Selektoren wie app.css nutzt – so folgt die Farbwelt dem Hell/Dunkel-Schalter und der Systemvorgabe ohne Neuzeichnen.

// Wo die Hauptfarbe einer Farbwelt einer festen Diagrammfarbe zu ähnlich wäre (Grün neben Grün, Orange neben Orange),
// bekommt diese Reihe einen deutlichen Gegensatz – sonst ließen sich Anteile im Ring nicht mehr unterscheiden.
const W = (dark, light) => ({ dark, light });
export const FARBWELTEN = lazy(() => ({
  aegis: { label: 'Ægis', text: t('colors.blauBisViolettDie'), swatch: ['#63c8ff', '#5a82ff', '#8f69ff'], vars: null },
  ozean: {
    label: t('colors.ozean'), text: t('colors.tuerkisUndTiefesBlau'), swatch: ['#2fd0e6', '#1593d8', '#2a5bd7'],
    vars: W(
      { accent: '#4fd3ea', 'accent-ink': '#04171d', grad: 'linear-gradient(135deg, #12b3cf 0%, #1484d6 50%, #2a55d6 100%)', 'blob-1': '#0b84b8', 'blob-2': '#1d4ed8', 'blob-3': '#0fb5a5', 'series-1': '#1ea5d6', 'series-7': '#5b8def' },
      { accent: '#0b6f8a', 'accent-ink': '#fff', grad: 'linear-gradient(135deg, #0aa2c0 0%, #0c78c8 50%, #2350cc 100%)', 'blob-1': '#7fd8ec', 'blob-2': '#8fb0ff', 'blob-3': '#86eadb', 'series-1': '#0e88b8', 'series-7': '#3a6ee0' }),
  },
  smaragd: {
    label: t('colors.smaragd'), text: t('colors.frischesGruenMitPetrol'), swatch: ['#3fdc9a', '#11a97a', '#0b7f86'],
    vars: W(
      { accent: '#4fe0a2', 'accent-ink': '#03190f', grad: 'linear-gradient(135deg, #18b57f 0%, #0d977a 50%, #0b6f86 100%)', 'blob-1': '#059669', 'blob-2': '#0f766e', 'blob-3': '#4d9a12', 'series-1': '#1fb784', 'series-7': '#3fb8c4' , 'series-3': '#3987e5' },
      { accent: '#03704f', 'accent-ink': '#fff', grad: 'linear-gradient(135deg, #12a673 0%, #0b8a6f 50%, #0a6a80 100%)', 'blob-1': '#8be3c0', 'blob-2': '#86d6cc', 'blob-3': '#bfe58a', 'series-1': '#0f9a6c', 'series-7': '#1e93a3' , 'series-3': '#2a78d6' }),
  },
  glut: {
    label: t('colors.glut'), text: t('colors.orangeUndRotWie'), swatch: ['#ffb44d', '#f26a2e', '#d6284f'],
    vars: W(
      { accent: '#ff9d66', 'accent-ink': '#1d0a02', grad: 'linear-gradient(135deg, #f08a1c 0%, #e5532a 50%, #c92554 100%)', 'blob-1': '#e1520b', 'blob-2': '#b8124a', 'blob-3': '#d48a06', 'series-1': '#f07a3a', 'series-7': '#e0507a' , 'series-2': '#3987e5' },
      { accent: '#a93509', 'accent-ink': '#fff', grad: 'linear-gradient(135deg, #e07812 0%, #d94a22 50%, #bd1f4c 100%)', 'blob-1': '#ffc08f', 'blob-2': '#ffa3bf', 'blob-3': '#ffd77a', 'series-1': '#d9601f', 'series-7': '#c93a66' , 'series-2': '#2a78d6' }),
  },
  amethyst: {
    label: t('colors.amethyst'), text: t('colors.violettUndIndigo'), swatch: ['#c99bff', '#9b5cf6', '#5b5ef0'],
    vars: W(
      { accent: '#c6a3ff', 'accent-ink': '#14072b', grad: 'linear-gradient(135deg, #a55cf2 0%, #7f46ee 50%, #4f52e6 100%)', 'blob-1': '#7c3aed', 'blob-2': '#b02ad0', 'blob-3': '#4f46e5', 'series-1': '#9a6cf0', 'series-7': '#d06bd8' },
      { accent: '#6424d0', 'accent-ink': '#fff', grad: 'linear-gradient(135deg, #9a4ff0 0%, #7238e6 50%, #4545da 100%)', 'blob-1': '#cdb0ff', 'blob-2': '#efa8f5', 'blob-3': '#b3b6ff', 'series-1': '#7d48e0', 'series-7': '#b544c2' }),
  },
  rose: {
    label: t('colors.ros'), text: t('colors.pinkUndBeere'), swatch: ['#ff9ec4', '#ec4c95', '#b02fc4'],
    vars: W(
      { accent: '#ff93bd', 'accent-ink': '#26061a', grad: 'linear-gradient(135deg, #f0558f 0%, #d6337f 50%, #a92dbd 100%)', 'blob-1': '#db2777', 'blob-2': '#9333ea', 'blob-3': '#f43f5e', 'series-1': '#ec5f9a', 'series-7': '#b46ae8' },
      { accent: '#b0145a', 'accent-ink': '#fff', grad: 'linear-gradient(135deg, #e8457f 0%, #c92a73 50%, #9a24b0 100%)', 'blob-1': '#ffb0d0', 'blob-2': '#d9b4ff', 'blob-3': '#ffb0bb', 'series-1': '#d23c7f', 'series-7': '#9145d0' }),
  },
  gold: {
    label: t('colors.gold'), text: t('colors.warmesGoldUndBernstein'), swatch: ['#ffd86b', '#eda21c', '#b8650d'],
    vars: W(
      { accent: '#f6c75a', 'accent-ink': '#1d1302', grad: 'linear-gradient(135deg, #d99a0c 0%, #c27a0a 50%, #9c540c 100%)', 'blob-1': '#ca8a04', 'blob-2': '#b45309', 'blob-3': '#5f8f10', 'series-1': '#e3a21f', 'series-7': '#d07a3a' , 'series-4': '#9085e9' },
      { accent: '#835400', 'accent-ink': '#fff', grad: 'linear-gradient(135deg, #c98a07 0%, #b06c08 50%, #8d4a0a 100%)', 'blob-1': '#ffe08a', 'blob-2': '#ffc28a', 'blob-3': '#d6eb9a', 'series-1': '#b97c06', 'series-7': '#b85f1d' , 'series-4': '#6250d6' }),
  },
  polar: {
    label: t('colors.polarlicht'), text: t('colors.mintHimmelblauUndLila'), swatch: ['#62f0c4', '#3bb8f2', '#a684fa'],
    vars: W(
      { accent: '#6ff0c6', 'accent-ink': '#02170f', grad: 'linear-gradient(135deg, #12a894 0%, #1f8fd6 50%, #7a5cf0 100%)', 'blob-1': '#10b981', 'blob-2': '#6366f1', 'blob-3': '#06b6d4', 'series-1': '#2fc6a2', 'series-7': '#8f7cf2' , 'series-3': '#3987e5' },
      { accent: '#0b6e66', 'accent-ink': '#fff', grad: 'linear-gradient(135deg, #0e9988 0%, #1a80c8 50%, #6a4ce4 100%)', 'blob-1': '#93ecd0', 'blob-2': '#b9b9ff', 'blob-3': '#92e2f0', 'series-1': '#109b80', 'series-7': '#6a55dc' , 'series-3': '#2a78d6' }),
  },
  graphit: {
    label: t('colors.graphit'), text: t('colors.zurueckhaltendInGrautoenen'), swatch: ['#d6dbe6', '#8a93a8', '#4a5366'],
    vars: W(
      { accent: '#cdd4e3', 'accent-ink': '#0c0f16', grad: 'linear-gradient(135deg, #6b7488 0%, #535c70 50%, #3d4557 100%)', 'blob-1': '#475569', 'blob-2': '#334155', 'blob-3': '#64748b', 'series-1': '#8d9bb8', 'series-7': '#b0a6c8' },
      { accent: '#353d4d', 'accent-ink': '#fff', grad: 'linear-gradient(135deg, #5c6579 0%, #485165 50%, #343c4e 100%)', 'blob-1': '#c4cbd8', 'blob-2': '#b7bfcd', 'blob-3': '#cfd6e0', 'series-1': '#5e6b86', 'series-7': '#7b6f9a' }),
  },
}));

// Farben einzelner Diagramme (Widget → „Darstellung“ → Farbe). Reihe 1 ist die Hauptfarbe, 2 der Gegensatz (z. B.
// „wichtig“), 3 und 4 weitere Anteile. Jede Reihe trägt auf hellem und dunklem Grund.
export const WIDGET_PALETTES = {
  ozean: ['#1ea5d6', '#f08a3a', '#2a5bd7', '#2fc6b4'],
  smaragd: ['#1aa877', '#e8a317', '#0b7f86', '#7cc443'],
  glut: ['#f07a2e', '#4f7fe0', '#d6284f', '#f2b134'],
  amethyst: ['#9661ee', '#e8a317', '#5457e8', '#d05fcf'],
  rose: ['#e84f8f', '#2fa7c6', '#a42fc2', '#f39a6b'],
  gold: ['#e0a019', '#5b6be0', '#b8650d', '#7aa83a'],
  polar: ['#26bf9c', '#a684fa', '#3baef0', '#f08ab0'],
  graphit: ['#7d89a3', '#e07a3a', '#4a5366', '#a8b1c4'],
  regenbogen: ['#3b82f6', '#ef4444', '#22c55e', '#f59e0b', '#a855f7', '#ec4899', '#06b6d4'],
};

/** CSS-Variablen für ein Diagramm-Widget mit eigener Farbe (null = Farben der Farbwelt). */
export function paletteStyle(key) {
  const colors = WIDGET_PALETTES[key];
  if (!colors) return null;
  return Object.fromEntries(colors.map((c, i) => [`--series-${i + 1}`, c]));
}

const block = (vars) => Object.entries(vars).map(([k, v]) => `--${k}: ${v};`).join(' ');

/** Farbwelt anwenden und auf diesem Gerät merken (der Server hat das letzte Wort, siehe app.js boot()). */
export function applyFarbwelt(key) {
  const world = FARBWELTEN[key] ? key : 'aegis';
  const vars = FARBWELTEN[world].vars;
  let style = document.getElementById('farbwelt-css');
  if (!style) { style = document.createElement('style'); style.id = 'farbwelt-css'; document.head.append(style); }
  const sel = `:root[data-farbwelt="${world}"]`;
  style.textContent = vars ? [
    `${sel} { ${block(vars.dark)} }`,
    `${sel}[data-theme="light"] { ${block(vars.light)} }`,
    `@media (prefers-color-scheme: light) { ${sel}:not([data-theme="dark"]) { ${block(vars.light)} } }`,
  ].join('\n') : '';
  document.documentElement.dataset.farbwelt = world;
  try { localStorage.setItem('aegis-farbwelt', world); } catch { /* ohne Speicher: nur für diese Sitzung */ }
  return world;
}

export function currentFarbwelt() {
  return document.documentElement.dataset.farbwelt || 'aegis';
}

try { applyFarbwelt(localStorage.getItem('aegis-farbwelt')); } catch { /* Standard */ }
