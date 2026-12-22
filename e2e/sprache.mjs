// UI test "Language" (0.91.0, nightly list L1): Profile → Sprache switches the interface between German and English.
// The choice is stored on the server (the same on every device) and sets <html lang>; without a choice the browser
// language decides. In L1 the frame (navigation, search, new chat, tab bar), relative times and number/date formats
// are translated – the pages follow in L2/L3.
// Run:  node e2e/sprache.mjs        (screenshots to docs/screenshots/1160-…1163-…)
import { spawn } from 'node:child_process';
import { mkdtempSync, mkdirSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';

const require = createRequire(import.meta.url);
const { chromium, devices } = require('playwright');

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const PORT = process.env.AEGIS_E2E_PORT || '8953';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-lang-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

let passed = 0;
const step = async (name, fn) => {
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) { console.error(`  ✗ ${name}`); throw error; }
};

let log = '';
const server = spawn(PYTHON, ['-m', 'aegis'], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, HOME: join(work, 'home'), AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0' },
});
server.stdout.on('data', (d) => { log += d; });
server.stderr.on('data', (d) => { log += d; });

let browser;
try {
  for (let i = 0; i < 150; i += 1) {
    try { if ((await fetch(`${BASE}/api/health`)).ok) break; } catch { /* not ready yet */ }
    await new Promise((r) => setTimeout(r, 150));
  }
  browser = await chromium.launch();
  const context = await browser.newContext({ viewport: { width: 1480, height: 1000 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  const api = context.request;
  const shot = async (name, target, block = 'center') => {
    if (target) await target.evaluate((el, b) => el.scrollIntoView({ block: b, behavior: 'instant' }), block);
    await page.mouse.move(5, 5);
    await page.waitForTimeout(500);
    await page.screenshot({ path: join(SHOTS, `${name}.png`) });
  };
  const navTexts = () => page.locator('#side-nav .nav-item span').allInnerTexts();

  await step('Account and one chat', async () => {
    assert.equal((await api.post(`${BASE}/api/auth/setup`, { data: ADMIN })).status(), 200);
    await api.put(`${BASE}/api/settings`, { data: { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' } });
    await page.goto(`${BASE}/#/chat`);
    await page.getByLabel('Nachricht').fill('Was steht heute an?');
    await page.getByLabel('Nachricht').press('Enter');
    await page.locator('.msg.assistant .msg-meta').first().waitFor({ timeout: 20000 });
  });

  await step('German browser: German by default, panel in the profile', async () => {
    await page.goto(`${BASE}/#/profil`);
    const panel = page.locator('.lang-panel');
    await panel.waitFor();
    assert.equal(await page.evaluate(() => document.documentElement.lang), 'de');
    assert.match(await panel.innerText(), /Sprache\n/);
    assert.match(await panel.innerText(), /Automatisch – wie der Browser \(Deutsch\)/);
    assert.equal(await panel.locator('[aria-checked="true"]').getAttribute('data-lang'), '');
    assert.match(await panel.locator('.lang-sample').innerText(), /24\.12\.2026.*1\.234\.567/);
    assert.ok((await navTexts()).includes('Wissen'));
    await shot('1160-sprache-profil', panel);
  });

  await step('English: frame, navigation, formats and <html lang> switch at once', async () => {
    await page.locator('.lang-panel [data-lang="en"]').click();
    await page.locator('.toast', { hasText: 'Language: English' }).waitFor();
    await page.waitForFunction(() => document.documentElement.lang === 'en');
    await page.locator('.lang-panel h3', { hasText: 'Language' }).waitFor();
    await page.locator('#side-nav .nav-item span', { hasText: /^Knowledge$/ }).waitFor({ timeout: 5000 }).catch(() => {});
    const nav = await navTexts();
    assert.ok(nav.includes('Knowledge') && nav.includes('Home') && !nav.includes('Wissen'), nav.join(', '));
    assert.equal((await page.locator('.new-chat span').innerText()).trim(), 'New chat');
    assert.match(await page.locator('.lang-panel .lang-sample').innerText(), /Dec 24, 2026.*1,234,567/);
    assert.equal((await (await api.get(`${BASE}/api/auth/status`)).json()).sprache, 'en');
    await page.waitForFunction(() => !document.querySelector('.toast'), null, { timeout: 15000 });
    await shot('1161-sprache-englisch', page.locator('.lang-panel'));
  });

  await step('The choice follows the account: a fresh browser and the phone start in English', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE', storageState: { cookies: (await context.storageState()).cookies, origins: [] } });
    const phonePage = await phone.newPage();
    phonePage.on('pageerror', (error) => errors.push(error.message));
    await phonePage.goto(`${BASE}/#/start`);
    await phonePage.locator('.tabbar .tab span', { hasText: 'Home' }).first().waitFor({ timeout: 15000 });
    assert.ok((await phonePage.locator('.tabbar .tab span').allInnerTexts()).includes('More'));
    assert.equal(await phonePage.evaluate(() => document.documentElement.lang), 'en');
    await phonePage.waitForTimeout(800);
    await phonePage.screenshot({ path: join(SHOTS, '1162-handy-englisch.png') });
    await phone.close();
  });

  await step('Automatic in an English browser: English without a choice, times in English', async () => {
    await api.put(`${BASE}/api/sprache`, { data: { sprache: '' } });
    const english = await browser.newContext({ viewport: { width: 1480, height: 1000 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'en-GB',
      storageState: { cookies: (await context.storageState()).cookies, origins: [] } });
    const enPage = await english.newPage();
    enPage.on('pageerror', (error) => errors.push(error.message));
    await enPage.goto(`${BASE}/#/profil`);
    const panel = enPage.locator('.lang-panel');
    await panel.waitFor();
    assert.equal(await enPage.evaluate(() => document.documentElement.lang), 'en');
    assert.match(await panel.innerText(), /Automatic – like the browser \(English\)/);
    assert.match(await panel.locator('.lang-sample').innerText(), /24 Dec 2026.*1,234,567/);  // en-GB order
    assert.match(await enPage.locator('.side-history, .conv-list, aside').first().innerText(), /just now|min ago/);
    await enPage.mouse.move(5, 5);
    await enPage.waitForTimeout(500);
    await enPage.screenshot({ path: join(SHOTS, '1163-sprache-automatisch.png') });
    await english.close();
  });

  await step('Back to German', async () => {
    await page.reload();
    await page.locator('.lang-panel [data-lang="de"]').click();
    await page.waitForFunction(() => document.documentElement.lang === 'de');
    assert.ok((await navTexts()).includes('Wissen'));
  });

  assert.deepEqual(errors, [], errors.join('\n'));
  console.log(`${passed} flows passed.`);
} catch (error) {
  console.error(error);
  console.error('--- Server ---\n', log.slice(-4000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
  rmSync(work, { recursive: true, force: true });
}
