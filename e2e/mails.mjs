// Oberflächentest „E-Mails“: Ægis findet Apple Mail und Thunderbird auf dem Rechner, liest die Mails (nachgebaute
// Postfächer aus tests/mail_fixtures.py), teilt sie in Rechnungen und Aufgaben auf und übernimmt eine Aufgabe ins
// Aufgaben-Board.
// Aufruf:  node e2e/mails.mjs        (Screenshots nach docs/screenshots/610-…619-…)
import { spawn, execFileSync } from 'node:child_process';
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
const PORT = process.env.AEGIS_E2E_PORT || '8812';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-mails-'));
const HOME = join(work, 'home');  // so tut der Server, als liefe er auf Robins Mac
const DROP = join(HOME, 'Documents', 'Ægis');
mkdirSync(SHOTS, { recursive: true });
mkdirSync(DROP, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

let passed = 0;
const step = async (name, fn) => {
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) { console.error(`  ✗ ${name}`); throw error; }
};

const py = (code, ...args) => execFileSync(PYTHON, ['-c', code, ...args], { cwd: ROOT, env: { ...process.env, HOME } });
py(`import sys
from pathlib import Path
from tests import mail_fixtures as mf
home = Path(sys.argv[1])
mf.build_apple(home)
mf.build_thunderbird(home)
mf.build_inbox(home / 'Documents' / 'Ægis' / 'E-Mail-Eingang')`, HOME);

let log = '';
const server = spawn(PYTHON, ['-m', 'aegis'], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, HOME, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0',
    AEGIS_DROP_DIR: DROP },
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
    if (target) await target.evaluate((el) => el.scrollIntoView({ block: 'start', behavior: 'instant' }));
    await page.mouse.move(5, 5);
    await page.waitForTimeout(500);
    await page.screenshot({ path: join(SHOTS, `${name}.png`) });
  };
  const idle = async () => {
    for (let i = 0; i < 100; i += 1) {
      const data = await (await api.get(`${BASE}/api/mails/overview`)).json();
      if (!data.running) return data;
      await page.waitForTimeout(200);
    }
    throw new Error('Abruf wird nicht fertig');
  };

  await step('Konto anlegen', async () => {
    assert.equal((await api.post(`${BASE}/api/auth/setup`, { data: ADMIN })).status(), 200);
    await api.put(`${BASE}/api/settings`, { data: { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' } });
    await page.goto(`${BASE}/#/mails`);
    await page.getByRole('heading', { name: 'Mails vom Mac oder PC holen' }).waitFor();
  });

  await step('Ægis findet Apple Mail und Thunderbird auf dem Rechner', async () => {
    await page.getByRole('link', { name: /gefunden – einrichten/ }).click();
    await page.getByRole('heading', { name: 'Woher kommen die Mails?' }).waitFor();
    await page.locator('.mail-found-row', { hasText: 'Apple Mail' }).waitFor();
    await page.locator('.mail-found-row', { hasText: 'Thunderbird' }).waitFor();
    await shot('610-mail-quellen-gefunden');
  });

  await step('Einrichten: Ægis liest die Mails und ordnet sie ein', async () => {
    await page.locator('.mail-found-row', { hasText: 'Apple Mail' }).getByRole('button', { name: 'Einrichten' }).click();
    await page.locator('.mail-source', { hasText: 'Apple Mail' }).waitFor();
    await idle();
    await page.locator('.mail-found-row', { hasText: 'Thunderbird' }).getByRole('button', { name: 'Einrichten' }).click();
    await page.locator('.mail-source', { hasText: 'Thunderbird' }).waitFor();
    await idle();
    await page.getByRole('button', { name: 'Eingangsordner einrichten' }).click();
    await page.locator('.mail-source', { hasText: 'Eingangsordner' }).waitFor();
    const data = await idle();
    assert.equal(data.stats.mails, 7);
    assert.equal(data.stats.rechnungen_offen, 2);
    await page.reload();
    await page.locator('.mail-source', { hasText: 'Thunderbird' }).getByText(/3 neue Mails/).waitFor();
    await shot('611-mail-quellen-eingerichtet');
  });

  await step('Überblick: offene Rechnungen und Aufgaben', async () => {
    await page.goto(`${BASE}/#/mails`);
    await page.locator('.kpi', { hasText: 'Offene Rechnungen' }).getByText('1.324,70 €').waitFor();
    await page.locator('.mail-invoice', { hasText: 'Stadtwerke Nordlicht' }).waitFor();
    await shot('612-mail-overview');
  });

  await step('Rechnungen: Mahnung überfällig, Lastschrift und PayPal erledigt', async () => {
    await page.getByRole('link', { name: /Rechnungen/ }).first().click();
    await page.getByRole('heading', { name: 'Rechnungen', exact: true }).waitFor();
    await page.locator('.mail-invoice.overdue', { hasText: 'Hausverwaltung Kranich' }).waitFor();
    await shot('613-mail-rechnungen');
    await page.getByRole('tab', { name: 'Bezahlt & Lastschrift' }).click();
    await page.locator('.mail-invoice', { hasText: 'Funkwerk Mobil' }).getByText('Wird abgebucht').waitFor();
    await page.locator('.mail-toolbar .segmented button', { hasText: 'Offen' }).click();
    await page.locator('.mail-invoice', { hasText: 'Stadtwerke Nordlicht' }).getByRole('button', { name: 'Bezahlt' }).click();
    await page.locator('.toast', { hasText: 'als bezahlt markiert' }).waitFor();
    await page.locator('.mail-invoice', { hasText: 'Stadtwerke Nordlicht' }).waitFor({ state: 'detached' });
    await api.patch(`${BASE}/api/mails/rechnungen/${(await (await api.get(`${BASE}/api/mails/rechnungen?status=alle`)).json()).items.find((i) => i.issuer === 'Stadtwerke Nordlicht').id}`, { data: { status: 'offen' } });
  });

  await step('Aufgaben: aus Mails erkannt, eine ins Aufgaben-Board', async () => {
    await page.goto(`${BASE}/#/mails/aufgaben`);
    await page.locator('.mail-task', { hasText: 'Präsentation für den Kunden' }).waitFor();
    await page.locator('.mail-task', { hasText: 'Vertragsseite' }).waitFor();
    assert.equal(await page.locator('.mail-task', { hasText: 'alte Folie' }).count(), 0, 'Zitate bringen keine Aufgaben');
    await shot('614-mail-aufgaben');
    await page.locator('.mail-task', { hasText: 'Vertragsseite' }).getByRole('button', { name: 'Ins Aufgaben-Board' }).click();
    await page.locator('.mail-task', { hasText: 'Vertragsseite' }).getByRole('link', { name: 'Im Aufgaben-Board' }).click();
    await page.locator('.todo', { hasText: 'Vertragsseite' }).waitFor();
    await shot('615-aufgaben-board-aus-mail');
  });

  await step('Eine Mail lesen: Rechnung mit PDF-Anhang', async () => {
    const list = await (await api.get(`${BASE}/api/mails/liste?q=Stadtwerke`)).json();
    await page.goto(`${BASE}/#/mails/mail/${list.items[0].id}`);
    await page.getByRole('heading', { name: 'Ihre Rechnung für November' }).waitFor();
    await page.locator('.mail-invoice', { hasText: '84,20 €' }).waitFor();
    const pdf = await api.get(`${BASE}/api/mails/mail/${list.items[0].id}/anhang?name=Rechnung_SW-2026-11873.pdf`);
    assert.equal(pdf.status(), 200);
    await shot('616-mail-lesen-rechnung');
  });

  await step('Posteingang mit Suche und Einordnung', async () => {
    await page.goto(`${BASE}/#/mails/posteingang`);
    await page.locator('.mi-row').first().waitFor();
    assert.equal(await page.locator('.mi-row').count(), 7);
    await shot('617-mail-posteingang');
  });

  await step('Einstellungen → E-Mail', async () => {
    await page.goto(`${BASE}/#/einstellungen?tab=email`);
    await page.getByRole('heading', { name: 'E-Mails abrufen und einordnen' }).waitFor();
    await shot('618-einstellungen-email-abruf');
  });

  await step('Auf dem iPhone', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE', storageState: await context.storageState() });
    const phonePage = await phone.newPage();
    phonePage.on('pageerror', (error) => errors.push(error.message));
    await phonePage.goto(`${BASE}/#/mails`);
    await phonePage.locator('.mail-invoice').first().waitFor();
    await phonePage.waitForTimeout(600);
    await phonePage.screenshot({ path: join(SHOTS, '619-handy-mails.png') });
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
