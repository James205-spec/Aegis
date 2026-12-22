// UI test "Health page" (roadmap P2): what is wrong is at the top with a repair button, the button really repairs, healthy
// loops are one line, phone layout. The test server (serve_zustand.py) breaks things on purpose.
// Run:  node e2e/zustand.mjs        (screenshots to docs/screenshots/1360-…1362-…)
import { spawn } from 'node:child_process';
import { mkdirSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';

const { chromium, devices } = createRequire(import.meta.url)('playwright');
const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const PORT = process.env.AEGIS_E2E_PORT || '8975';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-health-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

let passed = 0;
const step = async (name, fn) => {
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) { console.error(`  ✗ ${name}`); throw error; }
};
let log = '';
const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_zustand.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, HOME: join(work, 'home'), AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_DEMO_DELAY: '0' },
});
for (const stream of [server.stdout, server.stderr]) stream.on('data', (d) => { log += d; });

let browser;
try {
  console.log('Ægis health page');
  for (let i = 0; i < 150; i += 1) {
    try { if ((await fetch(`${BASE}/api/health`)).ok) break; } catch { /* not ready yet */ }
    await new Promise((r) => setTimeout(r, 150));
  }
  browser = await chromium.launch();
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  const shot = async (target, name) => {
    await target.mouse.move(5, 5);
    await target.waitForTimeout(700);
    await target.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled' });
  };
  const item = (target, key) => target.locator(`.hl-item[data-key="${key}"]`);

  await step('Problems first: a failed document, a stuck loop, no backup yet', async () => {
    assert.equal((await context.request.post(`${BASE}/api/auth/setup`, { data: ADMIN })).status(), 200);
    await context.request.put(`${BASE}/api/settings`, { data: { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' } });
    assert.equal((await context.request.post(`${BASE}/e2e/kaputt`)).status(), 200);
    await page.goto(`${BASE}/#/start`);
    await page.locator('.nav-item[data-nav="zustand"]').click();
    await page.locator('.hl-hero.fehler h2', { hasText: '1 Fehler' }).waitFor();
    await item(page, 'schleife:radar').getByText(/hängt seit/).waitFor();
    await item(page, 'wissen').getByText('Dokumente mit Fehler: 1').waitFor();
    await item(page, 'sicherung').getByText('Es gibt noch keine Sicherung').waitFor();
    assert.ok(!(await page.locator('main').innerText()).match(/health\.|undefined|\{\w+\}/), 'every text is filled in');
    await shot(page, '1360-health-problems');
  });

  await step('The repair button restarts the loop and indexes the document again', async () => {
    await item(page, 'schleife:radar').getByRole('button', { name: /Reparieren/ }).click();
    await page.locator('.hl-hero.hinweis').waitFor({ timeout: 20000 });
    await item(page, 'wissen').getByRole('button', { name: /Reparieren/ }).click();
    await item(page, 'wissen').and(page.locator('.ok')).waitFor({ timeout: 20000 });
    await page.getByText(/laufen normal/).click();
    assert.ok(await page.locator('.hl-item.ok[data-key^="schleife:"]').count() >= 10);
    await page.getByText(/1 Meldung/).click();
    assert.ok(!(await page.locator('.hl-log').innerText()).includes('geheim-4711'), 'no secrets in the error list');
    await shot(page, '1361-health-repaired');
  });

  await step('Phone: one column, nothing sticks out', async () => {
    await context.request.post(`${BASE}/e2e/kaputt`);
    const phoneContext = await browser.newContext({ ...devices['iPhone 13'], viewport: { width: 402, height: 874 }, colorScheme: 'dark', locale: 'de-DE', storageState: { cookies: await context.cookies(), origins: [] } });
    const phone = await phoneContext.newPage();
    phone.on('pageerror', (error) => errors.push(error.message));
    await phone.goto(`${BASE}/#/zustand`);
    await phone.locator('.hl-hero.fehler').waitFor();
    assert.ok(await phone.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), 'no sideways scrolling');
    await shot(phone, '1362-health-phone');
    await phoneContext.close();
  });

  assert.deepEqual(errors, [], `Browser errors: ${errors.join(' | ')}`);
  console.log(`\n${passed} steps passed.`);
} catch (error) {
  console.error(error, log.slice(-3000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
  rmSync(work, { recursive: true, force: true });
}
