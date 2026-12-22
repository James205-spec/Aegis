// Chat-Symbole (2026-12-01): In der PC-Version (und auf dem Handy) beim Schreiben und bei Werkzeugaufrufen
// Ægis-, Werkzeug- und Datenbank-Symbole über dem Text. Ursache waren zwei CSS-Regeln aus anderen Bereichen, die auch
// im Chat griffen: `.step-icon` (Install-Anleitung, 36 px) machte die Werkzeug-Symbole breiter als ihre 24-px-Spalte,
// und `.timeline` (Akten-Verlauf) malte im „Ablauf“ rechts Punkte und eine Linie über die Symbole.
// Dieser Ablauf stellt eine Frage mit Wissenssuche und misst in drei Größen, dass Symbole und Text sich nicht berühren.
//   node e2e/chat-symbole.mjs        (Prüfung + Screenshots 810–813)
import { spawn } from 'node:child_process';
import { mkdtempSync, mkdirSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';

const require = createRequire(import.meta.url);
const { chromium, devices } = require('playwright');

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const PORT = process.env.AEGIS_E2E_PORT || '8877';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-symbole-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

// Windows-PC mit 125 % Skalierung, 27-Zoll-Monitor (Auto-Vergrößerung) und iPhone
const SIZES = [
  { id: 'pc', label: 'Windows-PC Full HD mit 125 %', opts: { viewport: { width: 1536, height: 864 }, deviceScaleFactor: 1.25 }, live: '810-chat-werkzeug-live-pc', done: '811-chat-werkzeug-fertig-pc' },
  { id: 'gross', label: '27 Zoll 2560×1440', opts: { viewport: { width: 2560, height: 1440 }, deviceScaleFactor: 1 } },
  { id: 'handy', label: 'iPhone', opts: { ...devices['iPhone 13'] }, live: '812-handy-werkzeug-live', done: '813-handy-werkzeug-fertig' },
];

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_startseite.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  // langsam schreiben, damit sich der Live-Zustand (Werkzeug läuft, Text entsteht) fotografieren lässt
  env: { ...process.env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0.12', AEGIS_BACKGROUND: '0' },
});
let serverLog = '';
server.stdout.on('data', (d) => { serverLog += d; });
server.stderr.on('data', (d) => { serverLog += d; });

let passed = 0;
const step = async (name, fn) => {
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) { console.error(`  ✗ ${name}`); throw error; }
};

/** Symbole links neben Text: Symbol endet vor dem Text, und nichts Fremdes (Punkte, Linien) liegt darüber. */
const measure = (page) => page.evaluate(() => {
  const out = { steps: [], orbs: [], dots: 0 };
  for (const icon of document.querySelectorAll('.step .step-icon')) {
    // Layout-Maße (offset*) statt getBoundingClientRect: die Einblend-Animation skaliert die Zeile kurz
    const text = icon.nextElementSibling;
    if (!icon.offsetWidth || !text?.offsetWidth) continue;
    out.steps.push({ w: icon.offsetWidth, gap: text.offsetLeft - (icon.offsetLeft + icon.offsetWidth) });
  }
  for (const msg of document.querySelectorAll('.msg.assistant')) {
    const orb = msg.firstElementChild.getBoundingClientRect();
    const bubble = msg.querySelector('.bubble').getBoundingClientRect();
    out.orbs.push(bubble.left - orb.right);
  }
  for (const li of document.querySelectorAll('.steps li')) {
    for (const pseudo of ['::before', '::after']) {
      const c = getComputedStyle(li, pseudo).content;
      if (c && c !== 'none' && c !== 'normal') out.dots += 1;
    }
  }
  out.k = window.aegisScale?.scale || 1;
  return out;
});

const check = (m, where) => {
  assert.ok(m.steps.length, `${where}: keine Werkzeug-Zeile gefunden`);
  for (const s of m.steps) {
    assert.ok([24, 24 * m.k].some((w) => Math.abs(s.w - w) < 1.5), `${where}: Werkzeug-Symbol ${s.w} px breit statt 24`);
    assert.ok(s.gap >= 6, `${where}: Werkzeug-Symbol berührt den Text (Abstand ${s.gap.toFixed(1)} px)`);
  }
  for (const gap of m.orbs) assert.ok(gap >= 8 * m.k, `${where}: Ægis-Symbol berührt den Text (Abstand ${gap.toFixed(1)} px)`);
  assert.equal(m.dots, 0, `${where}: Punkte oder Linien über den Schritten`);
};

let browser;
try {
  for (let i = 0; i < 150; i += 1) {
    try { if ((await fetch(`${BASE}/api/health`)).ok) break; } catch { /* noch nicht bereit */ }
    await new Promise((r) => setTimeout(r, 150));
  }
  browser = await chromium.launch();
  const api = await browser.newContext();
  const call = async (method, path, data) => {
    const url = path.startsWith('/e2e') ? `${BASE}${path}` : `${BASE}/api${path}`;
    const response = await api.request.fetch(url, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };

  console.log('Chat-Symbole neben dem Text');
  await step('Konto, Wissen und Demo-Anbieter', async () => {
    await call('POST', '/auth/setup', ADMIN);
    await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' });
    await call('POST', '/e2e/startseite');
  });

  for (const size of SIZES) {
    const context = await browser.newContext({ ...size.opts, colorScheme: 'dark', locale: 'de-DE' });
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', (error) => errors.push(error.message));
    await page.goto(`${BASE}/`);
    await page.getByLabel('E-Mail').fill(ADMIN.email);
    await page.getByLabel('Passwort').fill(ADMIN.password);
    await page.getByRole('button', { name: 'Anmelden' }).click();
    await page.locator('.main, .tabbar').first().waitFor();
    await page.evaluate(() => { location.hash = '#/chat'; });
    const box = page.locator('.composer textarea');
    await box.waitFor();
    await box.fill('Was steht in unseren Unterlagen zur Urlaubsregelung und zu Reisekosten?');
    await page.locator('.composer .send').click();

    await step(`${size.label}: Während Ægis sucht und schreibt, liegen Symbole neben dem Text`, async () => {
      await page.locator('.msg.live .step').first().waitFor({ timeout: 20000 });
      await page.locator('.msg.live .md p').first().waitFor({ timeout: 20000 });
      await page.waitForTimeout(400);
      check(await measure(page), 'live');
      if (size.live) await page.screenshot({ path: join(SHOTS, `${size.live}.png`) });
    });

    await step(`${size.label}: Fertige Antwort mit aufgeklappten Arbeitsschritten und Ablauf rechts`, async () => {
      await page.waitForFunction(() => !document.querySelector('.msg.live'), null, { timeout: 60000 });
      await page.locator('.steps-summary summary').last().click();
      await page.waitForTimeout(500);
      check(await measure(page), 'fertig');
      if (size.done) await page.screenshot({ path: join(SHOTS, `${size.done}.png`), animations: 'disabled' });
      assert.deepEqual(errors, []);
    });
    await context.close();
  }
  console.log(`\n${passed} Prüfungen bestanden.`);
} catch (error) {
  console.error(serverLog.slice(-3000));
  throw error;
} finally {
  await browser?.close();
  server.kill();
}
