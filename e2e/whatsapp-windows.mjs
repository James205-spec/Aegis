// Oberflächentest „WhatsApp → Automatisch“ auf einem Windows-PC: Ægis findet WhatsApp für Windows selbst
// (Microsoft-Store-Paket unter %LOCALAPPDATA%\Packages), sagt ehrlich, dass die Chats dort verschlüsselt liegen,
// und gleicht stattdessen das iPhone-Backup aus der App „Apple-Geräte“ ab. Der Eingangsordner schlägt iCloud Drive vor.
// Aufruf:  node e2e/whatsapp-windows.mjs        (Screenshots nach docs/screenshots/680-…683-…)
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
const work = mkdtempSync(join(tmpdir(), 'aegis-wa-win-'));
// So tut der Server, als liefe er auf Robins PC: Benutzerprofil mit AppData, Apple-Backup und iCloud Drive
const PROFILE = join(work, 'Users', 'robin');
const WIN = {
  USERPROFILE: PROFILE, LOCALAPPDATA: join(PROFILE, 'AppData', 'Local'), APPDATA: join(PROFILE, 'AppData', 'Roaming'),
};
mkdirSync(SHOTS, { recursive: true });
for (const dir of Object.values(WIN)) mkdirSync(dir, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

let passed = 0;
const step = async (name, fn) => {
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) { console.error(`  ✗ ${name}`); throw error; }
};

const env = { ...process.env, HOME: PROFILE, ...WIN };
delete env.OneDrive;
execFileSync(PYTHON, ['-c', `import sys
from pathlib import Path
from tests import wadb_fixtures as wf
profile, local = Path(sys.argv[1]), Path(sys.argv[2])
wf.build_windows(local, 'verschluesselt')
container = wf.build(Path(sys.argv[3]) / 'quelle')
wf.build_backup(profile / 'Apple' / 'MobileSync' / 'Backup' / '00008110-001A2B3C4D5E', container)
(profile / 'iCloudDrive').mkdir()`, PROFILE, WIN.LOCALAPPDATA, work], { cwd: ROOT, env });

let log = '';
const server = spawn(PYTHON, ['-m', 'aegis'], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0',
    AEGIS_DROP_DIR: join(PROFILE, 'Documents', 'Ægis') },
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

  await step('Konto anlegen', async () => {
    assert.equal((await api.post(`${BASE}/api/auth/setup`, { data: ADMIN })).status(), 200);
    await api.put(`${BASE}/api/settings`, { data: { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' } });
  });

  await step('Ægis findet WhatsApp für Windows und sagt ehrlich: verschlüsselt', async () => {
    await page.goto(`${BASE}/#/whatsapp/auto`);
    await page.getByRole('heading', { name: 'Automatisch abgleichen' }).waitFor();
    const card = page.locator('.wa-auto-windows');
    await card.getByText('Gefunden – die Chats liegen dort verschlüsselt.').waitFor();
    assert.ok((await card.innerText()).includes('5319275A.WhatsAppDesktop_cv1g1gvanyjgm'), 'Pfad des Store-Pakets steht da');
    assert.ok((await card.innerText()).includes('umgeht diese Verschlüsselung nicht'));
    assert.equal(await page.locator('h3', { hasText: 'WhatsApp für Mac' }).count(), 0, 'auf dem PC keine Mac-Anleitung');
    await page.locator('h3', { hasText: 'iPhone-Backup (Apple-Geräte/iTunes)' }).waitFor();
    await shot('680-wa-windows-found');
  });

  await step('Stattdessen das iPhone-Backup aus „Apple-Geräte“: Chats wählen und abgleichen', async () => {
    await page.locator('.wa-auto-windows').getByRole('button', { name: 'iPhone-Backup verwenden' }).click();
    await page.locator('.wa-auto-chat').first().waitFor();
    await page.getByRole('checkbox', { name: 'Mama abgleichen' }).check();
    await page.getByRole('combobox', { name: 'Beziehung zu Mama' }).selectOption('familie');
    await page.getByRole('checkbox', { name: 'Lea abgleichen' }).check();
    await page.getByRole('combobox', { name: 'Beziehung zu Lea' }).selectOption('freunde');
    await page.getByRole('button', { name: 'Jetzt abgleichen' }).click();
    await page.locator('.toast', { hasText: 'neue Nachrichten übernommen' }).waitFor();
    const chats = await (await api.get(`${BASE}/api/whatsapp/chats`)).json();
    assert.ok(chats.some((c) => c.title === 'Mama') && chats.some((c) => c.title === 'Lea'));
    await page.waitForTimeout(1200);
    await page.reload();
    await page.locator('.wa-auto-touched').waitFor();
    await shot('681-wa-windows-backup-abgeglichen', page.locator('.wa-auto-source'));
  });

  await step('Eingangsordner: Ægis schlägt iCloud Drive auf dem PC vor', async () => {
    await page.getByText('Weitere Quelle hinzufügen').click();
    const inbox = page.locator('.wa-auto-inbox');
    await inbox.getByRole('button', { name: /iCloud Drive/ }).click();
    assert.ok((await inbox.locator('input').inputValue()).endsWith(join('iCloudDrive', 'WhatsApp-Eingang')));
    await shot('682-wa-windows-eingangsordner', page.locator('.wa-auto-windows'));
  });

  await step('Auf dem iPhone', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE', storageState: await context.storageState() });
    const phonePage = await phone.newPage();
    phonePage.on('pageerror', (error) => errors.push(error.message));
    await phonePage.goto(`${BASE}/#/whatsapp/auto`);
    await phonePage.locator('.wa-auto-source').first().waitFor();
    await phonePage.getByText('Weitere Quelle hinzufügen').click();
    await phonePage.locator('.wa-auto-windows').evaluate((el) => el.scrollIntoView({ block: 'start', behavior: 'instant' }));
    await phonePage.waitForTimeout(600);
    await phonePage.screenshot({ path: join(SHOTS, '683-handy-wa-windows.png') });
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
