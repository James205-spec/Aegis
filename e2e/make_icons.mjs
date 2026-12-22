// Erzeugt die App-Symbole (PWA) aus der Ægis-Kugel und – falls vorhanden – die Bildschirmfotos für den
// Installationsdialog aus docs/screenshots.  Aufruf:  node e2e/make_icons.mjs
import { existsSync, mkdirSync, readFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const { chromium } = require('playwright');

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const WEB = join(ROOT, 'aegis/web');
const ICONS = join(WEB, 'img/icons');
const SCREENS = join(WEB, 'img/screens');
mkdirSync(ICONS, { recursive: true });
mkdirSync(SCREENS, { recursive: true });

const orb = `data:image/svg+xml;base64,${readFileSync(join(WEB, 'img/aegis-orb.svg')).toString('base64')}`;
const uiSource = readFileSync(join(WEB, 'js/ui.js'), 'utf8');
const glyph = (name) => uiSource.match(new RegExp(`\\n  ${name}: '([^']+)'`))[1];

// Hintergrund wie in der App: tiefes Blau mit Polarlicht-Schimmer
const backdrop = `
  background:
    radial-gradient(60% 55% at 18% 12%, rgba(43, 99, 255, .55), transparent 70%),
    radial-gradient(55% 50% at 88% 70%, rgba(123, 63, 242, .5), transparent 70%),
    radial-gradient(50% 45% at 45% 105%, rgba(18, 184, 201, .45), transparent 70%),
    #060914;`;

const page = (body, size) => `<!doctype html><html><head><style>
  html, body { margin: 0; width: ${size}px; height: ${size}px; background: transparent; }
  .tile { position: absolute; inset: 0; display: grid; place-items: center; }
  .orb { display: block; }
</style></head><body>${body}</body></html>`;

const variants = [
  // „any“: nur die Kugel – rund, sieht auf jedem Hintergrund gut aus
  { file: 'icon-192.png', size: 192, body: (s) => `<div class="tile"><img class="orb" src="${orb}" width="${s * 0.96}"></div>` },
  { file: 'icon-512.png', size: 512, body: (s) => `<div class="tile"><img class="orb" src="${orb}" width="${s * 0.96}"></div>` },
  // „maskable“: vollflächig, die Kugel bleibt innerhalb der Schutzzone (80 % Durchmesser)
  { file: 'maskable-512.png', size: 512, body: (s) => `<div class="tile" style="${backdrop}"><img class="orb" src="${orb}" width="${s * 0.6}"></div>` },
  // iPhone/iPad: keine Transparenz, iOS rundet die Ecken selbst ab
  { file: 'apple-touch-icon.png', size: 180, body: (s) => `<div class="tile" style="${backdrop}"><img class="orb" src="${orb}" width="${s * 0.7}"></div>` },
  // Android: kleines einfarbiges Symbol in der Statusleiste (nur die Form zählt, Farbe setzt das System)
  { file: 'badge-96.png', size: 96, body: (s) => `<div class="tile"><svg viewBox="0 0 96 96" width="${s}" height="${s}">
      <circle cx="48" cy="48" r="40" fill="none" stroke="#fff" stroke-width="8"/>
      <text x="48" y="63" text-anchor="middle" font-family="Helvetica, Arial, sans-serif" font-weight="700" font-size="44" fill="#fff">Æ</text></svg></div>` },
  ...[['kurz-chat', 'chat'], ['kurz-aufgaben', 'tasks'], ['kurz-auftraege', 'clock'], ['kurz-wissen', 'book']].map(([file, name]) => ({
    file: `${file}.png`, size: 96, body: (s) => `<div class="tile" style="border-radius: 50%; background: linear-gradient(135deg, #63c8ff 0%, #5a82ff 48%, #8f69ff 100%);">
      <svg viewBox="0 0 24 24" width="${s * 0.5}" height="${s * 0.5}" fill="none" stroke="#fff" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="${glyph(name)}"/></svg></div>`,
  })),
];

const browser = await chromium.launch();
try {
  for (const variant of variants) {
    const context = await browser.newContext({ viewport: { width: variant.size, height: variant.size }, deviceScaleFactor: 1 });
    const tab = await context.newPage();
    await tab.setContent(page(variant.body(variant.size), variant.size));
    await tab.waitForFunction(() => [...document.images].every((img) => img.complete));
    await tab.screenshot({ path: join(ICONS, variant.file), omitBackground: true });
    await context.close();
    console.log(`  ✓ img/icons/${variant.file}`);
  }

  // Bildschirmfotos für den Installationsdialog (Android/Chrome) – verkleinert als JPEG
  const shots = [
    { from: '24-handy-antwort.png', to: 'handy.jpg', width: 780, height: 1688 },
    { from: '03-chat-antwort-mit-quellen.png', to: 'desktop.jpg', width: 1480, height: 920 },
  ];
  for (const shot of shots) {
    const source = join(ROOT, 'docs/screenshots', shot.from);
    if (!existsSync(source)) { console.log(`  – ${shot.from} fehlt (erst node e2e/run.mjs ausführen)`); continue; }
    const context = await browser.newContext({ viewport: { width: shot.width, height: shot.height }, deviceScaleFactor: 1 });
    const tab = await context.newPage();
    const data = `data:image/png;base64,${readFileSync(source).toString('base64')}`;
    await tab.setContent(`<style>html,body{margin:0}img{width:${shot.width}px;height:${shot.height}px;object-fit:cover;object-position:top;display:block}</style><img src="${data}">`);
    await tab.waitForFunction(() => document.images[0].complete);
    await tab.screenshot({ path: join(SCREENS, shot.to), type: 'jpeg', quality: 78 });
    await context.close();
    console.log(`  ✓ img/screens/${shot.to}`);
  }
} finally {
  await browser.close();
}
