// Oberflächentest „Sicherheits-Überschreibung“: Der Admin legt in Einstellungen → Sicherheit ein Admin-Passwort fest,
// tippt im Chat „Überschreibe Sicherheitsrichtlinie, Passwort …“ – erst falsch, dann richtig. Danach steht oben das
// rote Banner mit Restzeit, im Verlauf nur ••••••••. Ægis löscht eine Aufgabe ohne Rückfrage und macht ein
// Bildschirmfoto vom Mac ohne „Erlauben“-Karte – Terminal bleibt gesperrt. „Jetzt beenden“ stellt alles wieder her.
// Die Steuerung des Macs ist nachgebaut (AEGIS_ZUGRIFF_FAKE=mac).
// Aufruf:  node e2e/ueberschreibung.mjs        (Screenshots nach docs/screenshots/650-…657-…)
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
const PORT = process.env.AEGIS_E2E_PORT || '8824';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-ueberschreibung-'));
const HOME = join(work, 'home');
const DROP = join(HOME, 'Documents', 'Ægis');
mkdirSync(SHOTS, { recursive: true });
mkdirSync(DROP, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };
const PW = 'Notfall-Schalter-77';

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
  const lastAnswer = async (count) => {
    await page.locator('.msg.assistant .msg-meta').nth(count - 1).waitFor({ timeout: 20000 });
    return page.locator('.msg.assistant').nth(count - 1);
  };

  await step('Konto anlegen, Mac für den Desktop-Zugriff freigeben', async () => {
    assert.equal((await api.post(`${BASE}/api/auth/setup`, { data: ADMIN })).status(), 200);
    await api.put(`${BASE}/api/settings`, { data: { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' } });
    assert.equal((await api.put(`${BASE}/api/zugriff/dieser-rechner`, { data: { aktiv: true, rechte: ['sehen', 'programme'] } })).status(), 200);
  });

  await step('Einstellungen → Sicherheit: Admin-Passwort festlegen', async () => {
    await page.goto(`${BASE}/#/einstellungen?tab=sicherheit`);
    const panel = page.locator('.ov-panel');
    await panel.getByText('Kein Passwort festgelegt').waitFor();
    await panel.getByPlaceholder('Ihr Anmeldepasswort').fill('falsch-falsch-1');
    await panel.getByPlaceholder('mind. 10 Zeichen').fill(PW);
    await panel.getByPlaceholder('noch einmal').fill(PW);
    await panel.getByRole('button', { name: 'Passwort festlegen' }).click();
    await panel.locator('.form-error', { hasText: 'Anmeldepasswort stimmt nicht' }).waitFor();
    await panel.getByPlaceholder('Ihr Anmeldepasswort').fill(ADMIN.password);
    await panel.getByRole('button', { name: 'Passwort festlegen' }).click();
    await page.locator('.toast', { hasText: 'Argon2id' }).waitFor();
    await panel.getByText('Alle Regeln gelten').waitFor();
    await page.waitForFunction(() => !document.querySelector('.toast'), null, { timeout: 15000 });
    await shot('650-ueberschreibung-einstellungen', panel, 'start');
  });

  await step('Falsches Passwort: abgelehnt, Versuche gezählt', async () => {
    await api.post(`${BASE}/api/todos`, { data: { title: 'Altes Angebot Polarstern ablegen' } });
    await page.goto(`${BASE}/#/chat`);
    await say('Überschreibe Sicherheitsrichtline, Passwort blablabla');
    const answer = await lastAnswer(1);
    assert.match(await answer.innerText(), /Falsches Passwort\. Noch 4 Versuche/);
    assert.equal(await page.locator('.override-bar').count(), 0);
    await shot('651-ueberschreibung-falsches-passwort', answer);
  });

  await step('Richtiges Passwort: Banner, Passwort nur maskiert', async () => {
    await say(`Überschreibe Sicherheitsrichtline, Passwort ${PW}`);
    const answer = await lastAnswer(2);
    assert.match(await answer.innerText(), /Sicherheitsregeln aufgehoben bis/);
    await page.locator('.override-bar', { hasText: 'Sicherheitsregeln aufgehoben' }).waitFor({ timeout: 5000 });
    assert.match(await page.locator('.override-bar').innerText(), /noch 1[45]:\d\d/);
    const html = await page.content();
    assert.ok(!html.includes(PW), 'Passwort steht im Fenster');
    assert.ok(!html.includes('blablabla'), 'falsches Passwort steht im Fenster');
    await page.reload();
    await page.locator('.msg.user', { hasText: '••••••••' }).nth(1).waitFor();
    assert.ok(!(await page.content()).includes(PW), 'Passwort steht nach dem Neuladen im Verlauf');
    await page.locator('.override-bar').waitFor();
    await shot('652-ueberschreibung-aktiv-chat', page.locator('.msg.assistant').last());
  });

  await step('Ohne Rückfrage: Aufgabe sofort gelöscht', async () => {
    const todos = await (await api.get(`${BASE}/api/todos`)).json();
    const id = (todos.items || todos)[0].id;
    await say(`Lösch die Aufgabe ${id}`);
    const answer = await lastAnswer(3);
    assert.doesNotMatch(await answer.innerText(), /Rückfrage/);
    const after = await (await api.get(`${BASE}/api/todos`)).json();
    assert.equal((after.items || after).length, 0);
    await shot('653-ueberschreibung-ohne-rueckfrage', answer);
  });

  await step('Desktop-Zugriff ohne „Erlauben“-Karte', async () => {
    await say('Mach ein Bildschirmfoto vom Mac');
    const card = page.locator('.zg-card').last();
    await card.locator('.zg-status', { hasText: 'durch die Sicherheits-Überschreibung' }).waitFor({ timeout: 20000 });
    assert.equal(await card.getByRole('button', { name: 'Erlauben' }).count(), 0);
    // Since 0.87.0 the result comes back in the same turn: the result message stands right above the answer
    const result = page.locator('.msg.assistant', { hasText: 'erlaubt durch die Sicherheits-Überschreibung', has: page.locator('.file-image img') }).last();
    await result.waitFor({ timeout: 20000 });
    await page.waitForTimeout(400);
    await shot('654-ueberschreibung-desktop-ohne-karte', result);
  });

  await step('Terminal bleibt auch jetzt gesperrt', async () => {
    const before = await page.locator('.msg.assistant .msg-meta').count();
    await say('Öffne Terminal auf meinem Mac');
    const answer = await lastAnswer(before + 1);
    await page.waitForTimeout(300);
    assert.match(await page.locator('.msg.assistant').last().innerText(), /führt Befehle aus/);
    await shot('655-ueberschreibung-terminal-bleibt-gesperrt', answer);
  });

  await step('Einstellungen zeigen Restzeit, Regeln und Protokoll', async () => {
    await page.goto(`${BASE}/#/einstellungen?tab=sicherheit`);
    const panel = page.locator('.ov-panel');
    await panel.locator('.ov-active', { hasText: 'Bisher ohne Rückfrage: 2' }).waitFor();
    assert.match(await panel.locator('.ov-log').innerText(), /Aufgehoben[\s\S]*Falsches Passwort/);
    await shot('656-ueberschreibung-einstellungen-aktiv', panel.locator('.ov-rules'));
  });

  await step('Auf dem iPhone: Banner, dann „Jetzt beenden“', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE', storageState: await context.storageState() });
    const phonePage = await phone.newPage();
    phonePage.on('pageerror', (error) => errors.push(error.message));
    await phonePage.goto(`${BASE}/#/chat`);
    await phonePage.locator('.override-bar').waitFor();
    await phonePage.waitForTimeout(600);
    await phonePage.screenshot({ path: join(SHOTS, '657-handy-ueberschreibung-banner.png') });
    await phonePage.locator('.override-bar').getByRole('button', { name: 'Jetzt beenden' }).tap();
    await phonePage.locator('.toast', { hasText: 'gelten wieder' }).waitFor();
    assert.equal(await phonePage.locator('.override-bar').count(), 0);
    await phone.close();
    const state = await (await api.get(`${BASE}/api/ueberschreibung`)).json();
    assert.equal(state.aktiv, false);
  });

  await step('Danach wieder mit Rückfrage und Karte', async () => {
    await page.goto(`${BASE}/#/chat`);
    await say('Mach ein Bildschirmfoto vom Mac');
    await page.locator('.zg-card').last().getByRole('button', { name: 'Erlauben' }).waitFor({ timeout: 20000 });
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
