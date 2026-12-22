// UI test "English frame and sign-in" (0.94.0, nightly list L2a): in an English browser the first setup, the sign-in
// page, the frame around every page (sidebar, history, notifications, command palette) and the shared dialogs speak
// English. The sign-in page has its own language switch; a language picked there becomes the account's choice when the
// account has none yet, while an account with its own choice keeps it.
// Run:  node e2e/sprache-rahmen.mjs        (screenshots to docs/screenshots/1164-…1167-…)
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
const PORT = process.env.AEGIS_E2E_PORT || '8957';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-lang-frame-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Alex Morgan', email: 'alex@northwind.example', password: 'Northwind-Admin-2026' };
const COLLEAGUE = { name: 'Kim Berger', email: 'kim@northwind.example', password: 'Northwind-Team-2026' };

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
  const desk = { viewport: { width: 1480, height: 1000 }, deviceScaleFactor: 2, colorScheme: 'dark' };
  const context = await browser.newContext({ ...desk, locale: 'en-US' });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  const api = context.request;
  const shot = async (target, name) => {
    await target.mouse.move(5, 5);
    await target.waitForTimeout(500);
    await target.screenshot({ path: join(SHOTS, `${name}.png`) });
  };
  const card = page.locator('.auth-card');

  await step('First setup in an English browser speaks English, the switch on the page changes it at once', async () => {
    await page.goto(BASE);
    await card.locator('h1', { hasText: 'Welcome to Ægis' }).waitFor({ timeout: 15000 });
    assert.equal(await page.evaluate(() => document.documentElement.lang), 'en');
    const text = await card.innerText();
    for (const part of ['To start, create the administrator account', 'Create administrator account', 'Email address', 'Only an Argon2 hash is stored', 'on your server']) {
      assert.ok(text.includes(part), part);
    }
    assert.equal(await card.locator('.auth-lang .link.active').innerText(), 'English');
    await card.locator('.auth-lang button', { hasText: 'Deutsch' }).click();
    await card.locator('h1', { hasText: 'Willkommen bei Ægis' }).waitFor();
    assert.equal(await page.evaluate(() => document.documentElement.lang), 'de');
    await card.locator('.auth-lang button', { hasText: 'English' }).click();
    await card.locator('h1', { hasText: 'Welcome to Ægis' }).waitFor();
    await shot(page, '1164-ersteinrichtung-englisch');
  });

  await step('Setting up takes the language picked on the page over into the new account', async () => {
    await page.getByLabel('Name').fill(ADMIN.name);
    await page.getByLabel('Email address').fill(ADMIN.email);
    await page.getByLabel('Password').fill(ADMIN.password);
    await page.getByRole('button', { name: 'Create administrator account' }).click();
    await page.locator('.new-chat', { hasText: 'New chat' }).waitFor({ timeout: 15000 });
    await api.put(`${BASE}/api/settings`, { data: { company_name: 'Northwind Ltd', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' } });
    await page.waitForFunction(async () => (await (await fetch('/api/auth/status')).json()).sprache === 'en', null, { timeout: 5000 });
  });

  await step('Frame: history groups, row actions and the shared dialogs in English', async () => {
    await page.goto(`${BASE}/#/chat`);
    await page.getByLabel('Message').fill('What is on today?');
    await page.getByLabel('Message').press('Enter');
    await page.locator('.msg.assistant .msg-meta').first().waitFor({ timeout: 20000 });
    await page.goto(`${BASE}/#/start`);
    const group = page.locator('#conversation-list .conv-group').first();
    await group.waitFor({ timeout: 10000 });
    assert.equal(await group.innerText(), 'Today');
    const row = page.locator('#conversation-list .conv').first();
    await row.hover();
    assert.equal(await row.locator('.conv-actions button').first().getAttribute('title'), 'Rename');
    await row.locator('.conv-actions button[title="Delete conversation"]').click();
    const dialog = page.locator('.modal');
    await dialog.locator('h2', { hasText: 'Delete conversation?' }).waitFor();
    assert.match(await dialog.innerText(), /will be deleted permanently/);
    assert.deepEqual(await dialog.locator('.modal-actions .btn').allInnerTexts(), ['Cancel', 'Delete']);
    assert.equal(await dialog.locator('.sheet-close').getAttribute('aria-label'), 'Close');
    await shot(page, '1165-dialog-englisch');
    await dialog.getByRole('button', { name: 'Cancel' }).click();
    await dialog.waitFor({ state: 'detached' });
    const titles = await page.evaluate(() => ['.theme-btn', '.gear-btn', '.side-search', '.bell'].map((s) => document.querySelector(s)?.title));
    assert.deepEqual(titles, ['Switch light/dark', 'Customize sidebar', 'Search everything (Ctrl K)', 'Notifications']);
    await page.locator('.bell').click();
    await page.locator('.popover.notifications h3', { hasText: 'Notifications' }).waitFor();
    await page.locator('.bell').click();
  });

  await step('Command palette: actions, go to, best match and the knowledge search in English', async () => {
    await page.keyboard.press('Control+k');
    const palette = page.locator('.palette');
    await palette.waitFor();
    assert.equal(await palette.locator('input').getAttribute('placeholder'), 'Search everything or jump …');
    const groups = await palette.locator('h3').allTextContents();
    assert.ok(groups.includes('Actions') && groups.includes('Go to'), groups.join(', '));
    await palette.locator('input').fill('know');
    await palette.locator('h3', { hasText: 'Best match' }).waitFor();
    assert.match(await palette.innerText(), /Knowledge/);
    assert.match(await palette.innerText(), /Search company knowledge for “know”/);
    assert.doesNotMatch(await palette.innerText(), /Gehe zu|Aktionen|Firmenwissen/);
    await shot(page, '1166-befehlspalette-englisch');
    await page.keyboard.press('Escape');
  });

  await step('Signed out, the sign-in page stays English – also on the phone', async () => {
    await page.locator('.me-actions button[title="Sign out"]').click();
    await card.locator('h1', { hasText: 'Sign in' }).waitFor({ timeout: 10000 });
    assert.match(await card.innerText(), /Your AI agent at Northwind Ltd\./);
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'en-US' });
    const phonePage = await phone.newPage();
    phonePage.on('pageerror', (error) => errors.push(error.message));
    await phonePage.goto(BASE);
    await phonePage.locator('.auth-card h1', { hasText: 'Sign in' }).waitFor({ timeout: 15000 });
    await shot(phonePage, '1167-handy-anmelden-englisch');
    await phone.close();
  });

  await step("An account with its own choice keeps it, whatever was picked on the sign-in page", async () => {
    // Kim gets an account and chooses German in the profile; then signs in on a German browser after clicking "English"
    const admin = await browser.newContext({ ...desk, locale: 'de-DE' });
    const adminApi = admin.request;
    await adminApi.post(`${BASE}/api/auth/login`, { data: { email: ADMIN.email, password: ADMIN.password } });
    assert.equal((await adminApi.post(`${BASE}/api/users`, { data: { ...COLLEAGUE, role: 'mitarbeiter' } })).ok(), true);
    await admin.close();
    const german = await browser.newContext({ ...desk, locale: 'de-DE' });
    const dePage = await german.newPage();
    dePage.on('pageerror', (error) => errors.push(error.message));
    await dePage.request.post(`${BASE}/api/auth/login`, { data: { email: COLLEAGUE.email, password: COLLEAGUE.password } });
    await dePage.request.put(`${BASE}/api/sprache`, { data: { sprache: 'de' } });
    await dePage.request.post(`${BASE}/api/auth/logout`);
    await dePage.goto(BASE);
    await dePage.locator('.auth-card h1', { hasText: 'Anmelden' }).waitFor({ timeout: 15000 });
    await dePage.locator('.auth-lang button', { hasText: 'English' }).click();
    await dePage.locator('.auth-card h1', { hasText: 'Sign in' }).waitFor();
    await dePage.getByLabel('Email address').fill(COLLEAGUE.email);
    await dePage.getByLabel('Password').fill(COLLEAGUE.password);
    await dePage.getByRole('button', { name: 'Sign in' }).click();
    await dePage.locator('.new-chat', { hasText: 'Neuer Chat' }).waitFor({ timeout: 15000 });
    assert.equal(await dePage.evaluate(() => document.documentElement.lang), 'de');
    assert.equal((await (await dePage.request.get(`${BASE}/api/auth/status`)).json()).sprache, 'de');
    await german.close();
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
