// Oberflächentest „Pi zieht, Mac und PC bauen sich selbst“: Der Pi folgt main und läuft mit Stand 5e0c9a1, der
// gekoppelte Mac (Stand 4f9056f) zeigt oben einen Hinweis und im Bereich Einstellungen → Updates den neuen Stand, baut
// sich auf Knopfdruck selbst (nachgestelltes build.sh) und wartet mit dem Neustart, bis Ægis nichts mehr zu tun hat.
// Pi und Mac startet e2e/serve_geraete_update.py.
// Aufruf:  node e2e/geraete-update.mjs      (Screenshots nach docs/screenshots/540-…545-…)
import { spawn } from 'node:child_process';
import { mkdtempSync, mkdirSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const { chromium, devices } = require('playwright');

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const PORT = process.env.AEGIS_E2E_PORT || '8871';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-geraete-update-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

let passed = 0;
const step = async (name, fn) => {
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) { console.error(`  ✗ ${name}`); throw error; }
};

let serverLog = '';
let piUrl = '';
const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_geraete_update.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(work, 'mac'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0', AEGIS_BACKGROUND: '0' },
});
server.stdout.on('data', (d) => {
  serverLog += d;
  const match = String(d).match(/"pi": "([^"]+)"/);
  if (match) piUrl = match[1];
});
server.stderr.on('data', (d) => { serverLog += d; });

async function waitForServer() {
  for (let i = 0; i < 200; i += 1) {
    try { if (piUrl && (await fetch(`${BASE}/api/health`)).ok) return; } catch { /* noch nicht bereit */ }
    await new Promise((r) => setTimeout(r, 150));
  }
  throw new Error(`Server startet nicht:\n${serverLog}`);
}

async function login(page, base) {
  await page.goto(base);
  await page.getByLabel('E-Mail-Adresse').fill(ADMIN.email);
  await page.getByLabel('Passwort').fill(ADMIN.password);
  await page.getByRole('button', { name: 'Anmelden' }).click();
  await page.locator('.composer, textarea').first().waitFor();
}

let browser;
try {
  await waitForServer();
  browser = await chromium.launch();
  const context = await browser.newContext({ viewport: { width: 1480, height: 1000 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));

  await step('Mac: Hinweis oben – neuer Stand auf dem Pi', async () => {
    await login(page, BASE);
    const bar = page.locator('.device-update-bar');
    await bar.waitFor({ timeout: 15000 });
    await bar.getByText(/Neuer Stand auf dem Pi \(Stand 5e0c9a1\)/).waitFor();
    await bar.getByRole('button', { name: 'Jetzt aktualisieren' }).waitFor();
    await page.waitForTimeout(500);
    await page.screenshot({ path: join(SHOTS, '540-mac-hinweis-neuer-stand.png') });
  });

  await step('Mac: eigener Bereich „Updates“ mit Stand hier und auf dem Pi', async () => {
    await page.locator('.device-update-bar').getByRole('link', { name: 'Details' }).click();
    const panel = page.locator('.device-update');
    await panel.getByRole('heading', { name: /Updates auf diesem Mac/ }).waitFor();
    await panel.getByText('Neuer Stand auf dem Pi', { exact: true }).waitFor();
    await panel.getByText('Stand 4f9056f', { exact: true }).waitFor();
    await panel.getByText('Stand 5e0c9a1', { exact: true }).waitFor();
    await page.locator('.settings-nav, nav').getByText('Updates', { exact: true }).first().waitFor();
    await page.locator('.update-flow li.here').getByText('Mac und PC').waitFor();
    await page.locator('.device-update-bar').evaluate((el) => el.remove()).catch(() => {});
    await page.waitForTimeout(400);
    await page.screenshot({ path: join(SHOTS, '541-mac-bereich-updates.png') });
  });

  await step('„Jetzt aktualisieren“: der Mac baut sich selbst, Ægis läuft weiter', async () => {
    const panel = page.locator('.device-update');
    await panel.getByRole('button', { name: 'Jetzt aktualisieren' }).click();
    await panel.getByText('Baut gerade', { exact: true }).waitFor({ timeout: 15000 });
    await panel.getByText(/wird auf diesem Mac gebaut/).waitFor();
    await page.locator('.toast').first().waitFor({ state: 'detached', timeout: 9000 }).catch(() => {});
    await page.locator('.device-update-bar').evaluate((el) => el.remove()).catch(() => {});
    await page.waitForTimeout(400);
    await page.screenshot({ path: join(SHOTS, '542-mac-baut-sich-selbst.png') });
  });

  await step('Fertig gebaut: Neustart wartet, bis nichts mehr läuft', async () => {
    const panel = page.locator('.device-update');
    for (let i = 0; i < 40; i += 1) {
      await page.waitForTimeout(500);
      await page.reload();
      await page.locator('.device-update').waitFor();
      if (await panel.getByText('Gebaut – wartet auf Neustart', { exact: true }).isVisible().catch(() => false)) break;
    }
    await panel.getByText('Gebaut – wartet auf Neustart', { exact: true }).waitFor();
    await panel.getByRole('button', { name: 'Jetzt neu starten' }).waitFor();
    const bar = page.locator('.device-update-bar');
    await bar.getByText(/Stand 5e0c9a1 ist gebaut/).waitFor({ timeout: 15000 });
    await bar.getByRole('button', { name: 'Jetzt neu starten' }).waitFor();
    await page.waitForTimeout(400);
    await page.screenshot({ path: join(SHOTS, '543-mac-gebaut-wartet-auf-neustart.png') });
  });

  await step('Pi: folgt main, verteilt an Mac und PC', async () => {
    const piPage = await context.newPage();
    await login(piPage, piUrl);
    await piPage.goto(`${piUrl}/#/einstellungen?tab=updates`);
    const panel = piPage.locator('.update-panel');
    await panel.getByText(/jeder neue Stand, ohne GitHub-Build/).waitFor();
    await panel.getByText('4f9056f → 5e0c9a1').first().waitFor();
    await piPage.locator('.update-flow li.here').getByText('Raspberry Pi').waitFor();
    await piPage.waitForTimeout(400);
    await piPage.screenshot({ path: join(SHOTS, '544-pi-folgt-main.png') });
    // Einstellungen → Server verweist nur noch auf den eigenen Bereich
    await piPage.goto(`${piUrl}/#/einstellungen?tab=server`);
    await piPage.getByRole('link', { name: 'Zu den Updates' }).waitFor();
    await piPage.close();
  });

  await step('Handy', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE' });
    const phonePage = await phone.newPage();
    await login(phonePage, BASE);
    await phonePage.goto(`${BASE}/#/einstellungen?tab=updates`);
    const panel = phonePage.locator('.device-update');
    await panel.waitFor();
    await phonePage.locator('.device-update-bar').waitFor({ timeout: 15000 }).catch(() => {});
    await phonePage.waitForTimeout(500);
    await phonePage.screenshot({ path: join(SHOTS, '545-handy-updates.png') });
    await phone.close();
  });

  if (errors.length) throw new Error(`Fehler im Browser: ${errors.join('; ')}`);
  console.log(`\n${passed} Abläufe bestanden.`);
} catch (error) {
  console.error(error);
  console.error(serverLog.slice(-3000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
