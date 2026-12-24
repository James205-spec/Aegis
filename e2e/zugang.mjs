// UI test "Accessibility" (roadmap A1): every page has names, states and headings a screen reader can use and enough contrast in
// both themes; the whole app works with the keyboard alone; a page that redraws itself keeps the focus.
// Run:  node e2e/zugang.mjs        (screenshots to docs/screenshots/1375-…1378-…)
import { spawn } from 'node:child_process';
import { mkdirSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';
import { contrastProblems, problems } from './lib-zugang.mjs';

const { chromium, devices } = createRequire(import.meta.url)('playwright');
const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const PORT = process.env.AEGIS_E2E_PORT || '8982';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-access-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

let passed = 0;
const step = async (name, fn) => {
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) { console.error(`  ✗ ${name}`); throw error; }
};
let log = '';
const server = spawn(PYTHON, ['-m', 'aegis'], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, HOME: join(work, 'home'), AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_DEMO_DELAY: '0', AEGIS_MASTER_KEY: Buffer.alloc(32, 7).toString('base64') },
});
for (const stream of [server.stdout, server.stderr]) stream.on('data', (d) => { log += d; });

let browser;
try {
  console.log('Ægis accessibility');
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


  const PAGES = ['start', 'chat', 'team', 'akten', 'projekte', 'wissen', 'netz', 'recherche', 'whatsapp', 'mails', 'radar', 'aufgaben', 'auftraege', 'trading', 'skills',
    'labor', 'lokal', 'feintuning', 'benutzer', 'einstellungen', 'einstellungen?tab=modelle', 'einstellungen?tab=osint', 'einstellungen?tab=sprache',
    'einstellungen?tab=sicherung', 'protokoll', 'zustand', 'verbrauch', 'profil', 'seitenleiste', 'einrichten', 'weihnachten', 'weihnachten/geschenke', 'weihnachten/gruesse', 'aufnahmen'];
  const focused = (target = page) => target.evaluate(() => { const el = document.activeElement; return `${el.tagName} ${(el.getAttribute('aria-label') || el.textContent || el.name || '').trim().slice(0, 60)}`; });
  const press = async (...keys) => { for (const key of keys) { await page.keyboard.press(key); await page.waitForTimeout(60); } };

  await step('Sign-in page: names, contrast, and it works without a mouse', async () => {
    await page.goto(BASE);
    await page.locator('input[type="password"]').first().waitFor();
    assert.deepEqual(await problems(page), []);
    assert.equal((await context.request.post(`${BASE}/api/auth/setup`, { data: ADMIN })).status(), 200);
    await context.request.put(`${BASE}/api/settings`, { data: { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384', radar_enabled: false } });
    await context.request.post(`${BASE}/api/todos`, { data: { title: 'Angebot schreiben' } });
  });

  // Four windows share the pages: dark, light, phone and high contrast (nine pages, 1.3 times as much contrast is asked for)
  await step(`${PAGES.length} pages in dark, light, on the phone, in high contrast: names, states, headings, contrast`, async () => {
    const found = {};
    const big = { viewport: { width: 1280, height: 1400 } };
    const storageState = await context.storageState();
    const check = async (label, options, factor = 1, contrast = 'auto', pages = PAGES) => {
      const own = await browser.newContext({ locale: 'de-DE', storageState, reducedMotion: 'reduce', ...options });
      await own.addInitScript((value) => localStorage.setItem('aegis-kontrast', value), contrast);
      const reader = await (await browser.newContext()).newPage();
      const target = await own.newPage();
      for (const name of pages) {
        await target.goto(`${BASE}/#/${name}`);
        await target.locator('#main h1, #main .composer').first().waitFor({ timeout: 15000 });
        await target.waitForTimeout(700);
        for (const text of [...await problems(target), ...await contrastProblems(target, reader, factor)]) (found[text.replace(/zg-\d+/g, '#')] ||= []).push(`${label}:${name}`);
      }
      await own.close();
    };
    await Promise.all([check('dark', { ...big, colorScheme: 'dark' }), check('light', { ...big, colorScheme: 'light' }),
      check('phone', { ...devices['iPhone 13'], colorScheme: 'light' }), check('high', { ...big, colorScheme: 'dark' }, 1.3, 'hoch', ['start', 'chat', 'team', 'wissen', 'skills', 'lokal', 'einstellungen', 'zustand', 'profil'])]);
    assert.deepEqual(Object.entries(found).map(([text, where]) => `${text} (${where.slice(0, 3).join(', ')})`), []);
  });

  await step('Keyboard: jump link, sidebar with arrow keys, the new page gets the focus and the window title', async () => {
    await page.goto(`${BASE}/#/start`);
    await page.reload();
    await page.locator('#main h1').waitFor();
    await page.waitForTimeout(600);
    await press('Tab');
    assert.equal(await focused(), 'A Zum Inhalt springen');
    await shot(page, '1375-access-skip-link');
    await press('Enter');
    assert.match(await focused(), /^H1 /);
    await page.locator('.side-nav .nav-item[data-nav="start"]').focus();
    await press('ArrowDown', 'ArrowDown');
    assert.match(await focused(), /^A AI Team/);
    await press('Enter');
    await page.waitForFunction(() => document.title === 'AI Team – Ægis' && document.activeElement.tagName === 'H1');
    assert.equal(await page.locator('.side-nav [aria-current="page"]').innerText(), 'AI Team');
    await page.waitForFunction(() => document.getElementById('ansage')?.textContent === 'AI Team');
  });

  await step('Tabs with arrow keys, and a dialog that keeps the focus and gives it back', async () => {
    await page.goto(`${BASE}/#/aufgaben`);
    const tabs = page.locator('#main [role="tablist"] [role="tab"]');
    await tabs.first().waitFor();
    await tabs.first().focus();
    await press('ArrowRight', 'Enter');
    await page.waitForFunction(() => document.querySelectorAll('#main [role="tab"]')[1].getAttribute('aria-selected') === 'true');
    assert.equal(await page.locator('#main [role="tab"][aria-selected="true"]').count(), 1);
    await page.getByRole('button', { name: 'Neue Aufgabe' }).focus();
    await press('Enter');
    const dialog = page.getByRole('dialog', { name: 'Neue Aufgabe' });
    await dialog.waitFor();
    for (let i = 0; i < 25; i += 1) {
      await press('Tab');
      assert.ok(await dialog.evaluate((box) => box.contains(document.activeElement)), `after ${i + 1} × Tab still inside`);
    }
    await press('Shift+Tab');
    assert.ok(await dialog.evaluate((box) => box.contains(document.activeElement)));
    await press('Escape');
    await dialog.waitFor({ state: 'detached' });
    assert.match(await focused(), /^BUTTON Neue Aufgabe/);
  });

  await step('Notifications open and close with the keyboard', async () => {
    await page.locator('.bell').focus();
    await press('Enter');
    await page.locator('.popover').waitFor();
    await press('Escape');
    assert.equal(await page.locator('.popover').count(), 0);
    assert.ok(await page.evaluate(() => document.activeElement.classList.contains('bell')), 'back on the bell');
  });

  await step('A page that redraws itself keeps the focus on the same button', async () => {
    await page.goto(`${BASE}/#/aufgaben`);
    const button = page.getByRole('button', { name: 'Neue Aufgabe' });
    await button.waitFor();
    await press('Tab');
    await button.focus();
    await page.evaluate(() => { const head = document.querySelector('#main .page-head'); head.replaceWith(head.cloneNode(true)); });
    await page.waitForFunction(() => document.activeElement.textContent.includes('Neue Aufgabe'));
  });

  await step('Finished answers are announced, “?” shows the shortcuts', async () => {
    await page.goto(`${BASE}/#/chat`);
    await page.getByLabel('Nachricht').fill('Was kannst du?');
    await press('?');
    assert.equal(await page.getByRole('dialog').count(), 0, 'a question mark in the text is a question mark');
    await press('Backspace', 'Enter');
    await page.waitForFunction(() => /^Antwort von Ægis: .{20}/.test(document.getElementById('ansage')?.textContent || ''), null, { timeout: 20000 });
    await page.goto(`${BASE}/#/zustand`);
    await page.locator('#main h1').waitFor();
    await press('?');
    await page.getByRole('dialog', { name: 'Tastenkürzel' }).waitFor();
    assert.deepEqual(await problems(page), []);
    await shot(page, '1376-access-shortcuts');
    await press('Escape');
    await press('Control+k');
    const search = page.getByRole('combobox');
    await search.fill('aufg');
    await press('ArrowDown');
    assert.ok(await page.evaluate(() => document.getElementById(document.activeElement.getAttribute('aria-activedescendant'))?.getAttribute('aria-selected') === 'true'));
    assert.deepEqual(await problems(page), []);
    await press('Escape');
  });

  await step('Profile: high contrast at once and after a reload', async () => {
    await page.goto(`${BASE}/#/profil`);
    await page.getByRole('radio', { name: 'Hoher Kontrast' }).click();
    assert.equal(await page.evaluate(() => document.documentElement.dataset.kontrast), 'hoch');
    await page.reload();
    await page.locator('#anzeige').scrollIntoViewIfNeeded();
    assert.equal(await page.getByRole('radio', { name: 'Hoher Kontrast' }).getAttribute('aria-checked'), 'true');
    await shot(page, '1377-access-high-contrast');
    await page.evaluate(() => { document.documentElement.dataset.theme = 'light'; });
    await page.goto(`${BASE}/#/einstellungen`);
    await page.locator('#main h1').waitFor();
    await shot(page, '1378-access-high-contrast-light');
    await page.goto(`${BASE}/#/profil`);
    await page.locator('.contrast-choice').getByRole('radio', { name: 'Automatisch' }).click();
    assert.equal(await page.evaluate(() => document.documentElement.dataset.kontrast || ''), '');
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
