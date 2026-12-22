// Oberflächentest „Ablage auf dem Rechner“: Ægis legt eine erstellte Datei auf dem Gerät ab.
//   node e2e/drops.mjs
//
// 1. Mac-App (Backend auf demselben Rechner): Die Datei landet sofort im Ægis-Ordner, die Antwort zeigt den Pfad.
// 2. Ægis auf einem Server (Raspberry Pi), Browser und Handy: Karte „Ægis hat eine Datei für Sie“ mit „Speichern“.
// 3. Mac-App mit Ægis auf dem Server: Die App holt die Datei still ab und meldet den Pfad zurück.
import { spawn } from 'node:child_process';
import { existsSync, mkdtempSync, readFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';

const require = createRequire(import.meta.url);
const { chromium, devices } = require('playwright');

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const SHOTS = join(ROOT, 'docs/screenshots');
const PORT = Number(process.env.AEGIS_E2E_PORT || 8811);
const work = mkdtempSync(join(tmpdir(), 'aegis-drops-'));
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };
const QUESTION = 'Lege eine Notiz „Einkaufsliste Messe“ auf meinem Mac ab: Visitenkarten, Prospekte, Ladekabel, Wasser';

// So meldet sich die Mac-App in der Oberfläche (siehe MainWindow.swift, bridgeScript) – hier nachgestellt.
const fakeDesktop = (saveOk) => `
  window.__aegisCalls = [];
  Object.defineProperty(window, 'aegisDesktop', { value: Object.freeze({
    version: '0.4.0', platform: 'macOS',
    checkForUpdates() {}, setBadge() {}, openDataFolder() {}, openDropFolder() { window.__aegisCalls.push(['open']); },
    chooseDropFolder() { window.__aegisCalls.push(['choose']); },
    revealFile(path) { window.__aegisCalls.push(['reveal', path]); },
    ${saveOk ? `saveFile(drop) {
      window.__aegisCalls.push(['save', drop]);
      const path = '~/Documents/Ægis/' + (drop.subfolder ? drop.subfolder + '/' : '') + drop.name;
      setTimeout(() => window.dispatchEvent(new CustomEvent('aegis:desktop', { detail: { type: 'drop', id: drop.id, ok: true, name: drop.name, path } })), 200);
    },` : ''}
  }) });
  document.documentElement.classList.add('desktop-app');`;

function startServer(port, env) {
  const server = spawn(PYTHON, ['-m', 'aegis'], {
    cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
    env: { ...process.env, AEGIS_DATA_DIR: join(work, `data-${port}`), AEGIS_PORT: String(port), AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0.01', ...env },
  });
  let log = '';
  server.stdout.on('data', (d) => { log += d; });
  server.stderr.on('data', (d) => { log += d; });
  server.ready = (async () => {
    for (let i = 0; i < 120; i += 1) {
      try { if ((await fetch(`http://127.0.0.1:${port}/api/health`)).ok) return; } catch { /* noch nicht bereit */ }
      await new Promise((r) => setTimeout(r, 150));
    }
    throw new Error(`Server startet nicht:\n${log}`);
  })();
  return server;
}

async function setup(context, base) {
  const call = async (method, path, data) => {
    const response = await context.request.fetch(`${base}/api${path}`, { method, data, headers: { Origin: base } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };
  await call('POST', '/auth/setup', ADMIN);
  await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' });
  return call;
}

async function ask(page, text) {
  const box = page.getByRole('textbox', { name: /Nachricht/ });
  await box.fill(text);
  await page.getByRole('button', { name: 'Senden' }).click();
  await page.locator('.msg.assistant .drop-chip').last().waitFor({ timeout: 20000 });
  await page.waitForTimeout(600);
}

let passed = 0;
const step = async (name, fn) => {
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) { console.error(`  ✗ ${name}`); throw error; }
};

const folder = join(work, 'Documents', 'Ægis');
// HOME zeigt auf den Testordner, damit die Pfade wie auf dem Mac aussehen (~/Documents/Ægis/…)
const local = startServer(PORT, { AEGIS_DROP_DIR: folder, HOME: work });
const remote = startServer(PORT + 1, {});
const browser = await chromium.launch();
try {
  await Promise.all([local.ready, remote.ready]);
  console.log('Ægis Ablage auf dem Rechner');

  await step('Mac-App: Datei liegt sofort im Ægis-Ordner, die Antwort zeigt den Pfad', async () => {
    const base = `http://127.0.0.1:${PORT}`;
    const context = await browser.newContext({ viewport: { width: 1480, height: 920 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
    await context.addInitScript(fakeDesktop(false));
    await setup(context, base);
    const page = await context.newPage();
    await page.goto(`${base}/#/chat`);
    await ask(page, QUESTION);
    const file = join(folder, 'Einkaufsliste Messe.md');
    assert.ok(existsSync(file), 'Datei fehlt im Ægis-Ordner');
    assert.match(readFileSync(file, 'utf8'), /Visitenkarten, Prospekte/);
    const chip = page.locator('.drop-chip').last();
    assert.match(await chip.innerText(), /Auf dem Rechner abgelegt/);
    await chip.getByRole('button', { name: 'Im Finder zeigen' }).click();
    const calls = await page.evaluate(() => window.__aegisCalls);
    assert.equal(calls.at(-1)[0], 'reveal');
    assert.ok(calls.at(-1)[1].endsWith('Einkaufsliste Messe.md'));
    await page.screenshot({ path: join(SHOTS, '70-files-mac-chat.png') });

    await page.goto(`${base}/#/profil`);
    const panel = page.locator('section.drop-panel');
    await panel.getByText('Einkaufsliste Messe.md', { exact: true }).waitFor();
    assert.match(await panel.innerText(), /Ægis-Ordner:/);
    await panel.getByRole('button', { name: 'Anderen Ordner wählen …' }).waitFor();
    await panel.scrollIntoViewIfNeeded();
    await panel.screenshot({ path: join(SHOTS, '71-files-profile.png') });
    await context.close();
  });

  const base = `http://127.0.0.1:${PORT + 1}`;
  await step('Ægis auf dem Pi, Browser: Karte „Ægis hat eine Datei für Sie“ und Speichern', async () => {
    const context = await browser.newContext({ viewport: { width: 1480, height: 920 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE', acceptDownloads: true });
    await setup(context, base);
    const page = await context.newPage();
    await page.goto(`${base}/#/chat`);
    await ask(page, QUESTION);
    assert.match(await page.locator('.drop-chip').last().innerText(), /Für Ihre Geräte bereit/);
    const tray = page.locator('#drop-tray');
    await tray.getByText('Ægis hat eine Datei für Sie').waitFor({ timeout: 10000 });
    await page.screenshot({ path: join(SHOTS, '72-files-browser.png') });
    const [download] = await Promise.all([page.waitForEvent('download'), tray.getByRole('button', { name: 'Speichern' }).click()]);
    assert.equal(download.suggestedFilename(), 'Einkaufsliste Messe.md');
    assert.match(readFileSync(await download.path(), 'utf8'), /Ladekabel/);
    await tray.waitFor({ state: 'detached' });
    const state = await (await context.request.get(`${base}/api/drops`)).json();
    assert.equal(state.drops[0].status, 'abgelegt');
    assert.equal(state.drops[0].device, 'Browser');
    await context.close();
  });

  await step('Ægis auf dem Pi, iPhone: Karte über der Tab-Leiste', async () => {
    const context = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE' });
    await context.request.post(`${base}/api/auth/login`, { data: { email: ADMIN.email, password: ADMIN.password }, headers: { Origin: base } });
    const page = await context.newPage();
    await page.goto(`${base}/#/chat`);
    await ask(page, 'Speichere das Protokoll „Termin Hafenamt“ auf meinem Rechner: Liegeplatz 4 ab Montag bestätigt');
    await page.locator('#drop-tray').getByText('Ægis hat eine Datei für Sie').waitFor({ timeout: 10000 });
    await page.screenshot({ path: join(SHOTS, '73-files-phone.png') });
    await page.locator('#drop-tray').getByRole('button', { name: /verwerfen/ }).click();
    await page.locator('#drop-tray').waitFor({ state: 'detached' });
    await context.close();
  });

  await step('Mac-App mit Ægis auf dem Pi: holt die Datei still in den Ægis-Ordner', async () => {
    const context = await browser.newContext({ viewport: { width: 1480, height: 920 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
    await context.addInitScript(fakeDesktop(true));
    await context.request.post(`${base}/api/auth/login`, { data: { email: ADMIN.email, password: ADMIN.password }, headers: { Origin: base } });
    const page = await context.newPage();
    await page.goto(`${base}/#/chat`);
    await ask(page, 'Lege das Angebot „Hafenkran Wartung“ auf meinem Mac ab: 3 Termine im Quartal, 2.400 € netto');
    await page.locator('.drop-toast').waitFor({ timeout: 10000 });
    const calls = await page.evaluate(() => window.__aegisCalls.filter((c) => c[0] === 'save'));
    assert.equal(calls.length, 1, 'genau einmal abgeholt');
    assert.match(calls[0][1].url, /^\/api\/files\//);
    assert.equal(await page.locator('#drop-tray').count(), 0, 'keine Karte in der Mac-App');
    await page.waitForTimeout(300);
    await page.screenshot({ path: join(SHOTS, '74-ablage-mac-vom-pi.png') });
    const state = await (await context.request.get(`${base}/api/drops?pending=true`)).json();
    assert.equal(state.drops.length, 0, 'als abgelegt gemeldet');
    await context.close();
  });

  console.log(`\n${passed} Abläufe bestanden. Screenshots in docs/screenshots/7*-ablage-*.png`);
} finally {
  await browser.close();
  local.kill();
  remote.kill();
}
