// Oberflächentest „WhatsApp → Automatisch“: Ægis liest neue Nachrichten selbst aus der App „WhatsApp für Mac“
// (nachgebaute ChatStorage.sqlite), übernimmt ausgewählte Chats ohne Doppeltes, holt später Neues nach und
// importiert Exporte aus einem Eingangsordner.
// Aufruf:  node e2e/whatsapp-auto.mjs        (Screenshots nach docs/screenshots/170-…175-…)
import { spawn, execFileSync } from 'node:child_process';
import { mkdtempSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';

const require = createRequire(import.meta.url);
const { chromium, devices } = require('playwright');

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const PORT = process.env.AEGIS_E2E_PORT || '8811';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-wa-auto-'));
const HOME = join(work, 'home');  // so tut der Server, als liefe er auf Robins Mac
const INBOX = join(HOME, 'Documents', 'Ægis', 'WhatsApp-Eingang');
mkdirSync(SHOTS, { recursive: true });
mkdirSync(INBOX, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

let passed = 0;
const step = async (name, fn) => {
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) { console.error(`  ✗ ${name}`); throw error; }
};

// Beispieldaten: WhatsApp für Mac mit Mama, Lea, Bäckerei und Familiengruppe; Export von Mama (schon importiert)
// und von Lukas (kommt über den Eingangsordner)
const py = (code, ...args) => execFileSync(PYTHON, ['-c', code, ...args], { cwd: ROOT, env: { ...process.env, HOME } });
py(`import os, sys
from pathlib import Path
from tests import social_fixtures as fx, wadb_fixtures as wf
home = Path(sys.argv[1])
wf.build(home / 'Library' / 'Group Containers' / wf.GROUP)
for key, file in (('Mama', 'mama.zip'), ('Lukas', 'lukas.txt')):
    name, data = fx.EXPORTS[key][0]()
    (home.parent / file).write_bytes(data)`, HOME);

let log = '';
const server = spawn(PYTHON, ['-m', 'aegis'], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, HOME, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0',
    AEGIS_DROP_DIR: join(HOME, 'Documents', 'Ægis') },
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

  await step('Konto anlegen und Mama einmal von Hand importieren', async () => {
    assert.equal((await api.post(`${BASE}/api/auth/setup`, { data: ADMIN })).status(), 200);
    await api.put(`${BASE}/api/settings`, { data: { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' } });
    const preview = await (await api.post(`${BASE}/api/whatsapp/import`, { multipart: { file: { name: 'WhatsApp Chat - Mama.zip', mimeType: 'application/zip', buffer: readFileSync(join(work, 'mama.zip')) } } })).json();
    const done = await api.post(`${BASE}/api/whatsapp/import/${preview.token}`, { data: { me_name: 'Robin', relation: 'familie' } });
    assert.equal(done.status(), 200, await done.text());
  });

  let before = 0;
  await step('Ægis findet WhatsApp für Mac auf dem Rechner', async () => {
    before = (await (await api.get(`${BASE}/api/whatsapp/chats`)).json())[0].message_count;
    await page.goto(`${BASE}/#/whatsapp`);
    await page.getByRole('link', { name: 'Automatisch' }).click();
    await page.getByRole('heading', { name: 'Automatisch abgleichen' }).waitFor();
    await page.getByText('Auf diesem Mac gefunden.').waitFor();
    await page.locator('.wa-auto-why summary').click();
    await shot('170-wa-auto-gefunden');
  });

  await step('Verbinden: Mama ist schon ausgewählt, Lea und die Familie kommen dazu', async () => {
    await page.getByRole('button', { name: 'WhatsApp für Mac verbinden' }).click();
    await page.locator('.wa-auto-chat').first().waitFor();
    assert.ok(await page.getByRole('checkbox', { name: 'Mama abgleichen' }).isChecked(), 'importierter Chat ist vorausgewählt');
    assert.equal(await page.getByRole('checkbox', { name: 'Tagesschau abgleichen' }).count(), 0, 'Kanäle bleiben draußen');
    await page.getByRole('checkbox', { name: 'Lea abgleichen' }).check();
    await page.getByRole('combobox', { name: 'Beziehung zu Lea' }).selectOption('freunde');
    await page.getByRole('checkbox', { name: 'Familie ❤️ abgleichen' }).check();
    await shot('171-wa-auto-choose-chats', page.locator('.wa-auto-source'));
  });

  await step('Jetzt abgleichen: nur Neues, nichts doppelt', async () => {
    await page.getByRole('button', { name: 'Jetzt abgleichen' }).click();
    await page.locator('.toast', { hasText: 'neue Nachrichten übernommen' }).waitFor();
    await page.locator('.wa-auto-touched').waitFor();
    const chats = await (await api.get(`${BASE}/api/whatsapp/chats`)).json();
    const mama = chats.find((c) => c.title === 'Mama');
    assert.equal(mama.message_count, before + 4, 'aus dem Export Bekanntes kommt nicht doppelt');
    assert.ok(chats.some((c) => c.title === 'Lea') && chats.some((c) => c.title === 'Familie ❤️'));
    await page.waitForTimeout(1500);  // Sprachnachricht und Bild laufen im Hintergrund
    await page.reload();
    await page.locator('.wa-auto-touched').waitFor();
    await shot('172-wa-auto-synced', page.locator('.wa-auto-source'));
  });

  await step('WhatsApp schreibt weiter – Ægis holt es von selbst nach', async () => {
    py(`import datetime as dt, sys
from pathlib import Path
from tests import wadb_fixtures as wf
wf.add_message(Path(sys.argv[1]) / 'Library' / 'Group Containers' / wf.GROUP, wf.MAMA, dt.datetime.now(), False, 'Bis Sonntag, mein Schatz! Papa freut sich schon.')`, HOME);
    const sources = (await (await api.get(`${BASE}/api/whatsapp/auto`)).json()).sources;
    const out = await (await api.post(`${BASE}/api/whatsapp/auto/sources/${sources[0].id}/run`)).json();
    assert.equal(out.result.added, 1);
    const mama = (await (await api.get(`${BASE}/api/whatsapp/contacts`)).json()).find((c) => c.name === 'Mama');
    await page.goto(`${BASE}/#/whatsapp/kontakt/${mama.id}`);
    await page.getByText('Bis Sonntag, mein Schatz!').first().waitFor();
    const last = page.getByText('Bis Sonntag, mein Schatz!').first();
    await last.scrollIntoViewIfNeeded();
    await page.mouse.move(5, 5);
    await page.waitForTimeout(500);
    await page.screenshot({ path: join(SHOTS, '173-wa-auto-neue-nachricht.png') });
  });

  await step('Eingangsordner: Export hineinlegen, Ægis importiert selbst', async () => {
    writeFileSync(join(INBOX, 'WhatsApp Chat mit Lukas.txt'), readFileSync(join(work, 'lukas.txt')));
    await page.goto(`${BASE}/#/whatsapp/auto`);
    await page.getByText('Weitere Quelle hinzufügen').click();
    await page.getByRole('button', { name: 'Ordner beobachten' }).click();
    await page.locator('.wa-auto-source', { hasText: 'Eingangsordner' }).waitFor();
    await page.locator('.wa-auto-source', { hasText: 'Eingangsordner' }).getByRole('button', { name: 'Jetzt abgleichen' }).click();
    await page.locator('.wa-auto-source', { hasText: 'Eingangsordner' }).getByText('importiert').waitFor();
    const chats = await (await api.get(`${BASE}/api/whatsapp/chats`)).json();
    assert.ok(chats.some((c) => c.title === 'Lukas'), 'Lukas wurde aus dem Ordner importiert');
    await shot('174-wa-auto-eingangsordner', page.locator('.wa-auto-source', { hasText: 'Eingangsordner' }));
  });

  await step('Auf dem iPhone', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE', storageState: await context.storageState() });
    const phonePage = await phone.newPage();
    phonePage.on('pageerror', (error) => errors.push(error.message));
    await phonePage.goto(`${BASE}/#/whatsapp/auto`);
    await phonePage.locator('.wa-auto-source').first().waitFor();
    await phonePage.waitForTimeout(600);
    await phonePage.screenshot({ path: join(SHOTS, '175-handy-wa-auto.png') });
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
