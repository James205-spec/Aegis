// Oberflächentest „Desktop-Zugriff“: Robin gibt seinen Mac frei (Einstellungen → Desktop-Zugriff), bittet Ægis im
// Chat, den Rechner zu öffnen und etwas einzutippen, sieht die Karte mit „Erlauben“/„Ablehnen“, erlaubt – und bekommt
// das Ergebnis mit Bildschirmfoto ins Gespräch. Eine zweite Anfrage lehnt er ab. Die Steuerung des Macs ist
// nachgebaut (AEGIS_ZUGRIFF_FAKE=mac), der Ablauf dahinter (Anfrage, Knopf, Ausführung im Hintergrund) ist echt.
// Aufruf:  node e2e/zugriff.mjs        (Screenshots nach docs/screenshots/620-…626-…)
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
const PORT = process.env.AEGIS_E2E_PORT || '8823';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-zugriff-'));
const HOME = join(work, 'home');
const DROP = join(HOME, 'Documents', 'Ægis');  // Ægis-Ordner vorhanden = Ægis läuft als App auf diesem Rechner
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
    try { if ((await fetch(`${BASE}/api/health`)).ok) break; } catch { /* noch nicht bereit */ }
    await new Promise((r) => setTimeout(r, 150));
  }
  browser = await chromium.launch();
  const context = await browser.newContext({ viewport: { width: 1480, height: 1000 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  const api = context.request;
  const shot = async (name, target) => {
    if (target) await target.evaluate((el) => el.scrollIntoView({ block: 'center', behavior: 'instant' }));
    await page.mouse.move(5, 5);
    await page.waitForTimeout(500);
    await page.screenshot({ path: join(SHOTS, `${name}.png`) });
  };
  const say = async (text) => {
    await page.getByLabel('Nachricht').fill(text);
    await page.getByLabel('Nachricht').press('Enter');
  };

  await step('Konto anlegen', async () => {
    assert.equal((await api.post(`${BASE}/api/auth/setup`, { data: ADMIN })).status(), 200);
    await api.put(`${BASE}/api/settings`, { data: { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' } });
  });

  await step('Ohne Freigabe kann Ægis den Mac nicht bedienen', async () => {
    await page.goto(`${BASE}/#/chat`);
    await say('Mach ein Bildschirmfoto vom Mac');
    const answer = page.locator('.msg.assistant').last();
    await answer.locator('.msg-meta').waitFor({ timeout: 20000 });
    assert.match(await answer.innerText(), /Noch kein Rechner freigegeben/);
    assert.equal(await page.locator('.zg-card').count(), 0);
  });

  await step('Einstellungen → Desktop-Zugriff: Mac freigeben, Rechte wählen', async () => {
    await page.goto(`${BASE}/#/einstellungen?tab=zugriff`);
    await page.getByRole('heading', { name: /Dieser Mac/ }).waitFor();
    await page.locator('.switch-field', { hasText: 'Desktop-Zugriff erlauben' }).locator('.switch').click();
    await page.locator('.toast', { hasText: 'Ægis darf jetzt fragen' }).waitFor();
    await page.locator('.zg-right', { hasText: 'Programme öffnen' }).click();
    await page.locator('.zg-right.on', { hasText: 'Programme öffnen' }).waitFor();
    await page.locator('.zg-right', { hasText: 'Tippen und klicken' }).click();
    await page.locator('.zg-right.on', { hasText: 'Tippen und klicken' }).waitFor();
    await page.locator('.zg-device', { hasText: '3 von 3 Rechten' }).waitFor();
    await page.waitForFunction(() => !document.querySelector('.toast'), null, { timeout: 15000 });
    await shot('620-zugriff-einstellungen');
  });

  let first;
  await step('Im Chat: Ægis fragt mit Erlauben/Ablehnen – vorher passiert nichts', async () => {
    await page.goto(`${BASE}/#/chat`);
    await say('Öffne Rechner auf meinem Mac und tippe 12*7= ein');
    first = page.locator('.zg-card').last();
    await first.getByRole('button', { name: 'Erlauben' }).waitFor({ timeout: 20000 });
    assert.match(await first.innerText(), /Ægis möchte auf Ihren Mac zugreifen/);
    assert.match(await first.innerText(), /Programm „Rechner“ öffnen[\s\S]*Text eintippen: „12\*7=“[\s\S]*Bildschirmfoto machen/);
    assert.match(await first.innerText(), /Braucht: /);
    const list = await (await api.get(`${BASE}/api/zugriff`)).json();
    assert.equal(list.verlauf[0].status, 'wartet');
    await shot('621-zugriff-karte-erlauben', first);
  });

  await step('Ein „Ja“ im Text erlaubt nichts', async () => {
    await say('Ja');
    await page.locator('.msg.assistant .msg-meta').nth(1).waitFor({ timeout: 20000 });
    const list = await (await api.get(`${BASE}/api/zugriff`)).json();
    assert.equal(list.verlauf.length, 1, 'keine zweite Anfrage');
    assert.equal(list.verlauf[0].status, 'wartet');
  });

  await step('Erlauben: Der Mac führt aus, das Ergebnis kommt mit Bildschirmfoto ins Gespräch', async () => {
    await first.getByRole('button', { name: 'Erlauben' }).click();
    await page.locator('.toast', { hasText: 'Erlaubt' }).waitFor();
    const result = page.locator('.msg.assistant', { hasText: 'Zugriff auf' }).last();
    await result.locator('.file-image img').waitFor({ timeout: 20000 });
    assert.match(await result.innerText(), /erlaubt im Chat/);
    assert.match(await result.innerText(), /✓ Programm „Rechner“ öffnen/);
    await page.locator('.zg-card.tone-ok').first().waitFor();
    await page.waitForTimeout(400);
    await shot('622-zugriff-ergebnis', result);
  });

  await step('Ablehnen: Es passiert nichts', async () => {
    await page.goto(`${BASE}/#/chat`);
    await say('Welche Programme laufen auf meinem Mac?');
    const card = page.locator('.zg-card').last();
    await card.getByRole('button', { name: 'Ablehnen' }).click();
    await card.locator('.zg-status', { hasText: 'Abgelehnt im Chat' }).waitFor();
    await shot('623-zugriff-abgelehnt', card);
  });

  await step('Gesperrt: Terminal öffnet Ægis nie', async () => {
    await say('Öffne Terminal auf meinem Mac');
    const answer = page.locator('.msg.assistant').last();
    await answer.locator('.msg-meta').waitFor({ timeout: 20000 });
    await page.waitForTimeout(300);
    assert.match(await page.locator('.msg.assistant').last().innerText(), /führt Befehle aus/);
    await shot('624-zugriff-terminal-gesperrt', page.locator('.msg.assistant').last());
  });

  await step('Protokoll in den Einstellungen', async () => {
    await page.goto(`${BASE}/#/einstellungen?tab=zugriff`);
    const table = page.locator('.zg-log');
    await table.waitFor();
    assert.match(await table.innerText(), /Erledigt[\s\S]*|Abgelehnt/);
    await shot('625-zugriff-protokoll', page.getByRole('heading', { name: 'Ihre Rechner' }));
  });

  await step('Auf dem iPhone: Anfrage erlauben', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE', storageState: await context.storageState() });
    const phonePage = await phone.newPage();
    phonePage.on('pageerror', (error) => errors.push(error.message));
    await phonePage.goto(`${BASE}/#/chat`);
    await phonePage.getByLabel('Nachricht').fill('Mach ein Bildschirmfoto vom Mac');
    await phonePage.getByTitle('Senden', { exact: true }).tap();  // auf dem Handy macht Enter eine neue Zeile
    const card = phonePage.locator('.zg-card').last();
    await card.getByRole('button', { name: 'Erlauben' }).waitFor({ timeout: 20000 });
    await card.evaluate((el) => el.scrollIntoView({ block: 'center', behavior: 'instant' }));
    await phonePage.waitForTimeout(600);
    await phonePage.screenshot({ path: join(SHOTS, '626-handy-zugriff.png') });
    await phone.close();
  });

  assert.deepEqual(errors, [], errors.join('\n'));
  console.log(`${passed} Abläufe bestanden.`);
} catch (error) {
  console.error(error);
  console.error('--- Server ---\n', log.slice(-4000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
  rmSync(work, { recursive: true, force: true });
}
