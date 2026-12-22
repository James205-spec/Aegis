// UI test "Live session" (0.87.0): Robin allows a desktop request with „Live-Sitzung · 15 Min.“ instead of
// „Erlauben“. The next request from the same chat runs at once – no new card, the result comes back in the same answer.
// A band above the input shows the running session with „Beenden“; after ending it, Ægis asks with a card again.
// The Mac is simulated (AEGIS_ZUGRIFF_FAKE=mac); request, button, session check and execution are real.
// 0.90.0 (nightly list D6): inside the session Ægis clicks a button by its name – no coordinates, no screenshot first.
// 0.93.0 (D7): after acting steps the Mac reports only what changed in the controls, no screenshot.
// Run:  node e2e/zugriff-live.mjs        (screenshots to docs/screenshots/1150-…1156-…)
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
const PORT = process.env.AEGIS_E2E_PORT || '8951';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-live-'));
const HOME = join(work, 'home');
const DROP = join(HOME, 'Documents', 'Ægis');  // Ægis folder present = Ægis runs as the app on this computer
mkdirSync(SHOTS, { recursive: true });
mkdirSync(DROP, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

let passed = 0;
const step = async (name, fn) => {
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) { console.error(`  ✗ ${name}`); throw error; }
};

let log = '';
const server = spawn(PYTHON, ['-m', 'aegis'], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, HOME, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0',
    AEGIS_DROP_DIR: DROP, AEGIS_ZUGRIFF_FAKE: 'mac' },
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
  const say = async (text) => {
    await page.getByLabel('Nachricht').fill(text);
    await page.getByLabel('Nachricht').press('Enter');
  };
  const answers = () => page.locator('.msg.assistant .msg-meta').count();

  await step('Account, Mac released with all three rights', async () => {
    assert.equal((await api.post(`${BASE}/api/auth/setup`, { data: ADMIN })).status(), 200);
    await api.put(`${BASE}/api/settings`, { data: { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' } });
    const res = await api.put(`${BASE}/api/zugriff/dieser-rechner`, { data: { aktiv: true, rechte: ['sehen', 'programme', 'bedienen'] } });
    assert.equal(res.status(), 200);
  });

  let first;
  await step('Card offers „Live-Sitzung · 15 Min.“ next to Erlauben', async () => {
    await page.goto(`${BASE}/#/chat`);
    await say('Öffne Rechner auf meinem Mac und tippe 12*7= ein');
    first = page.locator('.zg-card').last();
    await first.getByRole('button', { name: /Live-Sitzung/ }).waitFor({ timeout: 20000 });
    assert.match(await first.innerText(), /15 Minuten lang laufen weitere Schritte aus diesem Chat sofort/);
    assert.equal(await page.locator('.zg-live-band:not([hidden])').count(), 0);
    await shot('1150-live-sitzung-karte', first);
  });

  await step('Start the session: first request runs, band above the input', async () => {
    await first.getByRole('button', { name: /Live-Sitzung/ }).click();
    await page.locator('.toast', { hasText: 'Live-Sitzung gestartet' }).waitFor();
    const result = page.locator('.msg.assistant', { hasText: 'Zugriff auf' }).last();
    await result.locator('.file-image img').waitFor({ timeout: 20000 });
    const band = page.locator('.zg-live-band:not([hidden]) .zg-live');
    await band.waitFor({ timeout: 10000 });
    assert.match(await band.innerText(), /Live-Sitzung auf „[^“]+“/);
    assert.match(await band.innerText(), /noch 1[45] Minuten/);
    await page.waitForFunction(() => !document.querySelector('.toast'), null, { timeout: 15000 });
    await shot('1151-live-sitzung-laeuft', result);
  });

  await step('Next request: no card, result in the same answer', async () => {
    const before = await answers();
    const started = Date.now();
    await say('Mach ein Bildschirmfoto vom Mac');
    await page.locator('.msg.assistant .msg-meta').nth(before).waitFor({ timeout: 20000 });
    const seconds = (Date.now() - started) / 1000;
    const reply = page.locator('.msg.assistant').last();
    assert.match(await reply.innerText(), /Erledigt – in der Live-Sitzung ohne neue Rückfrage/);
    assert.match(await reply.innerText(), /✓ Bildschirmfoto machen/);
    const card = page.locator('.zg-card').last();
    await card.locator('.zg-status', { hasText: 'in der Live-Sitzung' }).waitFor({ timeout: 10000 });
    assert.equal(await card.getByRole('button', { name: 'Erlauben' }).count(), 0);
    assert.ok(seconds < 10, `took ${seconds}s`);
    const list = await (await api.get(`${BASE}/api/zugriff`)).json();
    assert.ok(list.verlauf[0].decided_via.startsWith('sitzung:'));
    assert.equal(list.sitzungen[0].anfragen, 1);
    await page.waitForTimeout(400);
    await shot('1152-live-sitzung-ohne-karte', reply);
  });

  await step('Click by name: the Mac finds the button itself (D6)', async () => {
    const before = await answers();
    const started = Date.now();
    await say('Klicke auf „Vollbild“ auf meinem Mac');
    await page.locator('.msg.assistant .msg-meta').nth(before).waitFor({ timeout: 20000 });
    const reply = page.locator('.msg.assistant').last();
    const text = await reply.innerText();
    assert.match(text, /✓ Klick auf „Vollbild“ im vorderen Fenster – Knopf „Vollbild“ bei x \d+, y \d+ geklickt/);
    assert.ok((Date.now() - started) / 1000 < 10);
    const list = await (await api.get(`${BASE}/api/zugriff`)).json();
    assert.deepEqual(list.verlauf[0].schritte.map((s) => s.text).slice(0, 1), ['Klick auf „Vollbild“ im vorderen Fenster']);
    assert.match(list.verlauf[0].schritte[1].text, /^Danach: melden, was sich/);  // D7: look afterwards
    await page.waitForTimeout(400);
    await shot('1155-live-sitzung-klick-per-name', reply);
  });

  await step('Accessibility first: the next click reports only what changed (D7)', async () => {
    const before = await answers();
    await say('Klicke auf „Vollbild“ auf meinem Mac');
    await page.locator('.msg.assistant .msg-meta').nth(before).waitFor({ timeout: 20000 });
    const reply = page.locator('.msg.assistant').last();
    const text = await reply.innerText();
    assert.match(text, /Geändert seit dem letzten Blick/);
    assert.match(text, /~ Knopf „Vollbild“: an → –/);
    assert.ok(!/Knopf „Schließen“/.test(text), 'unchanged elements are only counted');
    assert.equal(await reply.locator('.file-image img').count(), 0);  // no screenshot needed
    await page.waitForTimeout(400);
    await shot('1156-live-sitzung-nur-aenderungen', reply);
  });

  await step('On the iPhone: band with Beenden above the input', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE', storageState: await context.storageState() });
    const phonePage = await phone.newPage();
    phonePage.on('pageerror', (error) => errors.push(error.message));
    const conv = page.url().split('#/chat/')[1];
    await phonePage.goto(`${BASE}/#/chat/${conv}`);
    await phonePage.locator('.zg-live-band:not([hidden]) .zg-live').waitFor({ timeout: 15000 });
    await phonePage.waitForTimeout(800);
    await phonePage.screenshot({ path: join(SHOTS, '1154-handy-live-sitzung.png') });
    await phone.close();
  });

  await step('Beenden: band disappears, Ægis asks with a card again', async () => {
    await page.locator('.zg-live-band .zg-live').getByRole('button', { name: 'Beenden' }).click();
    await page.locator('.toast', { hasText: 'Live-Sitzung beendet' }).waitFor();
    await page.locator('.zg-live-band[hidden]').waitFor({ state: 'attached', timeout: 5000 });
    await say('Welche Programme laufen auf meinem Mac?');
    const card = page.locator('.zg-card').last();
    await card.getByRole('button', { name: 'Erlauben' }).waitFor({ timeout: 20000 });
    await page.locator('.zg-card').first().locator('.zg-live.off', { hasText: 'Live-Sitzung beendet' }).waitFor({ timeout: 20000 });
  });

  await step('Settings → Desktop-Zugriff: Live-Sitzungen section', async () => {
    await page.goto(`${BASE}/#/einstellungen?tab=zugriff`);
    const panel = page.locator('.panel', { has: page.getByRole('heading', { name: 'Live-Sitzungen' }) });
    await panel.waitFor();
    assert.match(await panel.innerText(), /Gerade läuft keine\. Zuletzt: .* 3 Anfragen ohne Karte/);
    const table = page.locator('.zg-log');
    assert.match(await table.innerText(), /Live-Sitzung/);
    await shot('1153-live-sitzung-einstellungen', panel, 'start');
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
