// UI test "iPhone widget" (Claude app widget over Tailscale): profile panel, the page Profil → iPhone-Widget on the
// phone with the Tailscale login of the device, allowing it, the widget endpoints without any key (only through
// tailscale serve with an allowed login), previews idle and busy, desktop view.
//   node e2e/iphone-widget.mjs        (screenshots 1140–1146)
import { spawn } from 'node:child_process';
import { mkdtempSync, mkdirSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';

const require = createRequire(import.meta.url);
const { chromium, devices } = require('playwright');

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const PORT = process.env.AEGIS_E2E_PORT || '8871';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-iphone-widget-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };
const LOGIN = 'robin@example.com';
const TAILNET = { 'Tailscale-User-Login': LOGIN }; // what tailscale serve adds for a device of this tailnet user

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_startseite.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0', AEGIS_BACKGROUND: '0' },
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
    try { if ((await fetch(`${BASE}/api/health`)).ok) break; } catch { /* not ready yet */ }
    await new Promise((r) => setTimeout(r, 150));
  }
  browser = await chromium.launch();
  const desktop = await browser.newContext({ viewport: { width: 1480, height: 1000 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
  const call = async (method, path, data) => {
    const url = path.startsWith('/e2e') ? `${BASE}${path}` : `${BASE}/api${path}`;
    const response = await desktop.request.fetch(url, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };
  // the widget itself: no cookie, no key – only the header that tailscale serve adds
  const widget = (path, headers = TAILNET) => fetch(`${BASE}/api/widget${path}`, { headers });

  console.log('Ægis iPhone widget');
  await step('Account, AI team, fine-tuning (training running), research', async () => {
    await call('POST', '/auth/setup', ADMIN);
    await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384', osint_enabled: '1', radar_enabled: '1' });
    await call('POST', '/e2e/startseite');
  });

  await step('Without an allowed Tailscale login the widget gets nothing', async () => {
    assert.equal((await widget('/daten', {})).status, 401);
    assert.equal((await widget('/daten')).status, 401);
    assert.equal((await widget('/gehirn.png')).status, 401);
  });

  const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE', extraHTTPHeaders: TAILNET });
  const page = await phone.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('console', (msg) => { if (msg.type() === 'error' && !/401|403|404|409|422/.test(msg.text())) errors.push(msg.text()); });
  const shot = async (name) => { await page.waitForTimeout(400); await page.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled' }); };

  await step('Phone: profile shows the iPhone-Widget panel', async () => {
    await page.goto(`${BASE}/#/start`);
    await page.locator('input[type=email]').fill(ADMIN.email);
    await page.locator('input[type=password]').fill(ADMIN.password);
    await page.locator('button[type=submit]').click();
    await page.locator('.start-hello h1').waitFor();
    await page.goto(`${BASE}/#/profil`);
    const panel = page.locator('section.panel', { hasText: 'iPhone-Widget' });
    await panel.waitFor();
    await panel.scrollIntoViewIfNeeded();
    await shot('1140-phone-profile-iphone-widget');
    await panel.getByRole('link', { name: 'Widget einrichten' }).click();
    await page.locator('.page-head h1', { hasText: 'iPhone-Widget' }).waitFor();
  });

  await step('Phone: page recognises the Tailscale login, previews idle-or-busy widget', async () => {
    await page.getByText(`über Tailscale als ${LOGIN} verbunden`).waitFor();
    const imgs = page.locator('.iw-shot img');
    assert.equal(await imgs.count(), 3);
    await page.waitForFunction(() => [...document.querySelectorAll('.iw-shot img')].every((img) => img.complete && img.naturalWidth > 0));
    assert.ok(await page.locator('a.back[href="#/profil"]').isVisible(), 'back link');
    await shot('1141-phone-iphone-widget-page');
  });

  await step('Phone: allow this Tailscale login – the widget can read now', async () => {
    await page.getByRole('button', { name: 'Diese Tailscale-Anmeldung freigeben' }).click();
    await page.locator('.iw-list li', { hasText: LOGIN }).waitFor();
    const data = await (await widget('/daten')).json();
    assert.ok(data.anzahl >= 2, `running tasks: ${data.anzahl}`);
    assert.ok(data.aufgaben.some((t) => /Training/.test(t.titel) && t.prozent !== null), 'training with percent');
    assert.ok(data.gehirn.neuronen > 60 && data.bild_stand);
    const png = await widget('/gehirn.png?b=342&h=162&s=3');
    assert.equal(png.status, 200);
    writeFileSync(join(SHOTS, '1144-widget-brain-picture.png'), Buffer.from(await png.arrayBuffer()));
    // a request from outside this machine may not vouch for a login (only tailscale serve on loopback)
    await page.locator('.iw-list').scrollIntoViewIfNeeded();
    await shot('1142-phone-iphone-widget-allowed');
  });

  await step('Previews of the widget picture: small, medium, large while tasks run', async () => {
    for (const [size, name] of [['medium', '1145-widget-medium-tasks'], ['large', '1146-widget-large-tasks']]) {
      const res = await widget(`/bild?groesse=${size}&s=3&tz=Europe/Berlin`);
      assert.equal(res.status, 200);
      assert.ok(Number(res.headers.get('x-aegis-laeuft')) >= 2);
      writeFileSync(join(SHOTS, `${name}.png`), Buffer.from(await res.arrayBuffer()));
    }
  });

  await step('Desktop: the same page with list and long-press-free delete button', async () => {
    const dpage = await desktop.newPage();
    await dpage.goto(`${BASE}/#/profil/widget`);
    await dpage.locator('.iw-list li', { hasText: LOGIN }).waitFor();
    await dpage.getByText('Öffne diese Seite am besten auf dem iPhone').waitFor(); // no tailnet header on this browser
    await dpage.waitForFunction(() => [...document.querySelectorAll('.iw-shot img')].every((img) => img.complete && img.naturalWidth > 0));
    await dpage.waitForTimeout(300);
    await dpage.screenshot({ path: join(SHOTS, '1143-iphone-widget-desktop.png'), animations: 'disabled' });
    await dpage.locator('.iw-list li button[title="Freigabe entfernen"]').click();
    await dpage.locator('.modal').getByRole('button', { name: 'Entfernen' }).click();
    await dpage.getByText('Noch keine Freigabe').waitFor();
    assert.equal((await widget('/daten')).status, 401, 'revoked');
  });

  assert.deepEqual(errors, []);
  console.log(`\n${passed} steps passed – screenshots in docs/screenshots (1140–1146)`);
} catch (error) {
  console.error(error);
  console.error(serverLog.slice(-3000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
