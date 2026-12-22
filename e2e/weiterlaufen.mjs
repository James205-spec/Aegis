// Oberflächentest „KI-Aufträge laufen weiter“: Chat verlassen, während Ægis schreibt – die Antwort läuft auf dem
// Server weiter, die Seitenleiste zeigt es, und zurück im Chat geht es live weiter. Dazu: zurück in die richtige
// Unterrubrik und – nach dem Schließen und erneuten Öffnen des Fensters – an der zuletzt offenen Stelle.
//   node e2e/weiterlaufen.mjs     (Screenshots 470–475)
import { spawn } from 'node:child_process';
import { mkdtempSync, mkdirSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';

const require = createRequire(import.meta.url);
const { chromium } = require('playwright');

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const PORT = process.env.AEGIS_E2E_PORT || '8851';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-weiter-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

// Der Demo-Anbieter schreibt hier langsam (etwa 3 Wörter je Sekunde) – so bleibt Zeit, den Chat zu verlassen.
const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_osint.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0.3' },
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
  const context = await browser.newContext({ viewport: { width: 1480, height: 920 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
  let page = await context.newPage();
  const errors = [];
  const watch = (p) => {
    p.on('pageerror', (error) => errors.push(error.message));
    p.on('console', (msg) => { if (msg.type() === 'error' && !/401|403|404|409|422/.test(msg.text())) errors.push(msg.text()); });
  };
  watch(page);
  const call = async (method, path, data) => {
    const response = await context.request.fetch(`${BASE}/api${path}`, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };
  const shot = async (name) => {
    await page.mouse.move(5, 5);
    await page.waitForTimeout(300);
    await page.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled' });
  };
  const liveWords = () => page.locator('.msg.assistant.live .md').innerText().then((t) => t.trim().split(/\s+/).filter(Boolean).length).catch(() => 0);
  const ask = async (text) => {
    await page.getByLabel('Nachricht').fill(text);
    await page.getByLabel('Nachricht').press('Enter');
    await page.locator('.msg.assistant.live').waitFor();
    await page.waitForFunction(() => (document.querySelector('.msg.assistant.live .md')?.innerText || '').trim().split(/\s+/).length >= 8, null, { timeout: 30000 });
  };

  console.log('Ægis: KI-Aufträge laufen weiter');
  await call('POST', '/auth/setup', ADMIN);
  await call('PUT', '/settings', { llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' });
  // Eine kleine Wissensdatenbank, damit Ægis ausführlich (mit Quellen) antwortet
  const kb = await call('POST', '/kb', { name: 'Handbuch', description: 'Regeln und Richtlinien' });
  const handbook = [
    '# Reiserichtlinie der Nordlicht GmbH',
    'Dienstreisen werden vorab im Reiseportal beantragt und von der Teamleitung freigegeben. Die Bahn hat Vorrang vor dem Flugzeug, bei Fahrten über vier Stunden ist die erste Klasse erlaubt.',
    'Hotels bis 120 Euro pro Nacht bucht jede Mitarbeiterin und jeder Mitarbeiter selbst, teurere Hotels nur mit Freigabe. Die Verpflegungspauschale beträgt 14 Euro bei mehr als acht Stunden Abwesenheit und 28 Euro für volle Tage.',
    'Belege werden innerhalb von vier Wochen über die Reisekostenabrechnung eingereicht. Mietwagen sind nur erlaubt, wenn Bahn und Nahverkehr nicht zumutbar sind; getankt wird mit der Firmenkarte.',
  ].join('\n\n');
  const upload = await context.request.post(`${BASE}/api/kb/${kb.id}/documents`, {
    headers: { Origin: BASE }, multipart: { files: { name: 'Reiserichtlinie.md', mimeType: 'text/markdown', buffer: Buffer.from(handbook) } },
  });
  assert.ok(upload.ok(), await upload.text());
  for (let i = 0; i < 100; i += 1) {
    const { documents } = await call('GET', `/kb/${kb.id}/documents`);
    if (documents.length && documents.every((d) => ['indexiert', 'fehler'].includes(d.status))) break;
    await new Promise((r) => setTimeout(r, 150));
  }
  let convId;

  await step('Ægis schreibt eine Antwort', async () => {
    await page.goto(`${BASE}/#/chat`);
    await page.getByLabel('Nachricht').waitFor();
    await ask('Was regelt unsere Reiserichtlinie zu Bahn, Hotel, Verpflegung und Belegen?');
    convId = page.url().split('#/chat/')[1];
    assert.ok(convId, 'neuer Chat hat eine Adresse');
    await shot('470-chat-antwort-laeuft');
  });

  let wordsWhenLeaving = 0;
  await step('Anderer Bereich: Die Antwort läuft weiter, die Seitenleiste zeigt es', async () => {
    wordsWhenLeaving = await liveWords();
    await page.locator('.sidebar .nav-item[data-nav="wissen"]').click();
    await page.getByRole('heading', { name: 'Wissen' }).first().waitFor();
    await page.locator(`.conv[href="#/chat/${convId}"] .conv-live .spinner`).waitFor({ timeout: 10000 });
    const data = await call('GET', `/conversations/${convId}`);
    assert.equal(data.running, true, 'Server schreibt weiter');
    await page.waitForTimeout(2500);  // Ægis schreibt weiter, während man woanders ist
    await shot('471-anderer-bereich-antwort-laeuft');
  });

  await step('Zurück über „Chat“: derselbe Chat, die KI hat weitergeschrieben und schreibt live weiter', async () => {
    await page.locator('.sidebar .nav-item[data-nav="chat"]').click();
    await page.waitForURL(`**/#/chat/${convId}`);
    await page.locator('.msg.assistant.live').waitFor({ timeout: 10000 });
    await page.waitForFunction((n) => (document.querySelector('.msg.assistant.live .md')?.innerText || '').trim().split(/\s+/).length > n + 4, wordsWhenLeaving, { timeout: 20000 });
    await shot('472-zurueck-antwort-laeuft-weiter');
    await page.locator('.msg.assistant.live').waitFor({ state: 'detached', timeout: 120000 });
    const data = await call('GET', `/conversations/${convId}`);
    assert.equal(data.running, false);
    assert.deepEqual(data.messages.map((m) => m.role), ['user', 'assistant']);
    assert.equal(await page.locator('.msg.assistant').count(), 1, 'Antwort genau einmal');
    await page.locator(`.conv[href="#/chat/${convId}"] .conv-live`).waitFor({ state: 'detached', timeout: 10000 });
  });

  await step('Zurück in die richtige Unterrubrik', async () => {
    await page.locator('.sidebar .nav-item[data-nav="einstellungen"]').click();
    await page.getByRole('heading', { name: 'Einstellungen' }).waitFor();
    await page.locator('.settings-layout').getByRole('button', { name: 'Telegram' }).first().click();
    await page.waitForURL('**/#/einstellungen?tab=telegram');
    await page.locator('.sidebar .nav-item[data-nav="start"]').click();
    await page.locator('.start-hello h1').waitFor();
    await page.locator('.sidebar .nav-item[data-nav="einstellungen"]').click();
    await page.waitForURL('**/#/einstellungen?tab=telegram');
    await page.waitForTimeout(400);
    await shot('473-zurueck-in-der-unterrubrik');
    // Zweiter Klick im selben Bereich: zur Übersicht
    await page.locator('.sidebar .nav-item[data-nav="einstellungen"]').click();
    await page.waitForURL(/#\/einstellungen$/);
  });

  await step('Fenster zu, während Ægis schreibt – wieder geöffnet geht es im Chat live weiter', async () => {
    await page.goto(`${BASE}/#/chat`);
    await page.getByLabel('Nachricht').waitFor();
    await ask('Wann darf ich laut Reiserichtlinie einen Mietwagen nehmen und wie hoch ist die Verpflegungspauschale?');
    const second = page.url().split('#/chat/')[1];
    await page.close();  // Fenster geschlossen (in der Windows-App läuft Ægis jetzt im Hintergrund zu Ende)
    await new Promise((r) => setTimeout(r, 2500));
    page = await context.newPage();
    watch(page);
    await page.goto(`${BASE}/`);  // Fenster neu geöffnet: Startadresse ohne Unterseite
    await page.waitForURL(`**/#/chat/${second}`);
    await page.locator('.msg.assistant.live').waitFor({ timeout: 10000 });
    await page.waitForFunction(() => (document.querySelector('.msg.assistant.live .md')?.innerText || '').trim().split(/\s+/).length >= 12, null, { timeout: 20000 });
    await shot('474-fenster-neu-geoeffnet-antwort-laeuft');
    await page.locator('.msg.assistant.live').waitFor({ state: 'detached', timeout: 120000 });
    await page.waitForTimeout(500);
    await shot('475-antwort-fertig');
    const data = await call('GET', `/conversations/${second}`);
    assert.deepEqual(data.messages.map((m) => m.role), ['user', 'assistant']);
  });

  assert.deepEqual(errors, [], `Fehler in der Konsole:\n${errors.join('\n')}`);
  console.log(`\n${passed} Abläufe bestanden.`);
} catch (error) {
  console.error(error);
  console.error(serverLog.slice(-3000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
