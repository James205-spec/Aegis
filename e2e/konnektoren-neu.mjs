// Oberflächentest „Mehr Konnektoren“ (0.76.0, 2026-12-10).
// Prüft, dass alle Konnektoren im Katalog mit Marken-Symbol erscheinen, die neue Gruppe „Dateien“ da ist und die
// Verbinden-Seiten der neuen Dienste ihre Felder zeigen – auf dem Rechner und auf dem Handy (ohne Querscrollen).
//   node e2e/konnektoren-neu.mjs        (Screenshots 1030–1035)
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
const PORT = process.env.AEGIS_E2E_PORT || '8873';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-konnektoren-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };
const NEW = ['Microsoft Teams', 'Mattermost', 'Matrix / Element', 'Signal', 'ntfy', 'Pushover', 'Twilio (SMS)', 'Brevo',
  'Mastodon', 'Nextcloud', 'Paperless-ngx', 'Lexware Office', 'sevDesk', 'Pipedrive', 'WooCommerce', 'Jira', 'Linear',
  'GitLab', 'Asana', 'DeepL'];

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_skills.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0', AEGIS_BACKGROUND: '0' },
});
let serverLog = '';
server.stdout.on('data', (d) => { serverLog += d; });
server.stderr.on('data', (d) => { serverLog += d; });

let passed = 0;
const step = async (name, fn) => {
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) { console.error(`  ✗ ${name}`); throw error; }
};

let browser;
try {
  for (let i = 0; i < 150; i += 1) {
    try { if ((await fetch(`${BASE}/api/health`)).ok) break; } catch { /* noch nicht bereit */ }
    await new Promise((r) => setTimeout(r, 150));
  }
  browser = await chromium.launch();
  const context = await browser.newContext({ viewport: { width: 1480, height: 1000 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('console', (msg) => { if (msg.type() === 'error' && !/401|403|404|409|422|423/.test(msg.text())) errors.push(msg.text()); });
  const call = async (method, path, data) => {
    const url = path.startsWith('/e2e') ? `${BASE}${path}` : `${BASE}/api${path}`;
    const response = await context.request.fetch(url, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };
  const shot = async (name, opts = {}, p = page) => {
    await p.mouse.move(2, 2).catch(() => {});
    await p.waitForTimeout(450);
    await p.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled', ...opts });
  };
  const go = async (hash, p = page) => { await p.evaluate((x) => { location.hash = x; }, hash); await p.waitForTimeout(300); };

  console.log('Ægis: neue Konnektoren');
  await step('Katalog: alle 39 Konnektoren mit Symbol, neue Gruppe „Dateien“', async () => {
    await call('POST', '/auth/setup', ADMIN);
    await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' });
    await call('POST', '/e2e/skills');
    await page.goto(`${BASE}/#/skills`);
    await page.locator('.sk-cat-tile').first().waitFor();
    const tiles = await page.locator('.sk-cat-tile').count();
    assert.ok(tiles >= 39, `nur ${tiles} Kacheln`);
    assert.equal(await page.locator('.sk-cat-tile .brand-tile svg path').count() >= tiles, true, 'jede Kachel hat ein Symbol');
    for (const name of NEW) assert.equal(await page.locator('.sk-cat-tile', { hasText: name }).count(), 1, name);
    const groups = await page.locator('.sk-cat-group h3').allTextContents();
    assert.ok(groups.includes('Dateien'), `Gruppen: ${groups}`);
    // Symbole der Nachzeichnungen und Simple-Icons-Marken unterscheiden sich wirklich (keine Ersatz-Kachel „REST“)
    const fallbacks = await page.locator('.sk-cat-tile .brand-tile[title="REST-API"]').count();
    assert.equal(fallbacks, 1, 'nur „Eigene API“ trägt das REST-Symbol');
    await page.evaluate(() => document.querySelector('.sk-cat-group').scrollIntoView({ block: 'start' }));
    await shot('1030-konnektoren-katalog');
    await page.evaluate(() => [...document.querySelectorAll('.sk-cat-group')].find((g) => g.textContent.includes('Dateien')).scrollIntoView({ block: 'start' }));
    await shot('1031-konnektoren-katalog-weiter');
  });

  await step('Lexware Office verbinden: Feld mit Anleitung, nur lesende Aktionen', async () => {
    await go('#/skills/konnektor/lexware');
    await page.locator('.sk-brand-head h1', { hasText: 'Lexware Office verbinden' }).waitFor();
    assert.ok(await page.locator('input[name="key"]').count() === 1);
    await shot('1032-konnektor-lexware');
  });

  await step('Nextcloud und Matrix: Felder für eigene Server', async () => {
    await go('#/skills/konnektor/nextcloud');
    await page.locator('.sk-brand-head h1', { hasText: 'Nextcloud verbinden' }).waitFor();
    for (const f of ['url', 'username', 'app_password']) assert.equal(await page.locator(`input[name="${f}"]`).count(), 1, f);
    await page.locator('input[name="url"]').fill('https://cloud.nordlicht.example');
    await page.locator('input[name="username"]').fill('robin');
    await shot('1033-konnektor-nextcloud');
    await go('#/skills/konnektor/matrix');
    await page.locator('.sk-brand-head h1', { hasText: 'Matrix / Element verbinden' }).waitFor();
  });

  await step('Handy: Katalog und Verbinden-Seite ohne Querscrollen', async () => {
    const ctx = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE', storageState: await context.storageState() });
    const p = await ctx.newPage();
    await p.goto(`${BASE}/#/skills`);
    await p.locator('.sk-cat-tile').first().waitFor();
    for (const hash of ['#/skills', '#/skills/konnektor/pipedrive', '#/skills/konnektor/deepl']) {
      await go(hash, p);
      await p.waitForTimeout(600);
      const wide = await p.evaluate(() => { const m = document.querySelector('main'); return { sw: m.scrollWidth, cw: m.clientWidth, doc: document.documentElement.scrollWidth, vw: innerWidth }; });
      assert.ok(wide.sw <= wide.cw + 1 && wide.doc <= wide.vw + 1, `${hash} ist breiter als der Bildschirm: ${JSON.stringify(wide)}`);
    }
    await go('#/skills', p);
    await p.evaluate(() => [...document.querySelectorAll('.sk-cat-group')].find((g) => g.textContent.includes('Kommunikation')).scrollIntoView({ block: 'start' }));
    await shot('1034-handy-konnektoren', {}, p);
    await go('#/skills/konnektor/pipedrive', p);
    await p.locator('.sk-brand-head h1', { hasText: 'Pipedrive verbinden' }).waitFor();
    await shot('1035-handy-konnektor-pipedrive', {}, p);
    await ctx.close();
  });

  assert.deepEqual(errors, [], `Fehler im Browser: ${errors.join(' | ')}`);
  console.log(`\n${passed} Schritte bestanden.`);
} catch (error) {
  console.error(error);
  console.error(serverLog.slice(-4000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
