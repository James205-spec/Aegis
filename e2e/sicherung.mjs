// UI test "Backups" (roadmap P1): choose a disk, note the code, back up, run the restore test, unplug the disk – and
// restore everything on a second, empty Ægis from the first-setup page.
// Run:  node e2e/sicherung.mjs        (screenshots to docs/screenshots/1350-…1355-…)
import { spawn } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, readdirSync, renameSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';

const { chromium, devices } = createRequire(import.meta.url)('playwright');
const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const PORT = Number(process.env.AEGIS_E2E_PORT || 8971);
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-backup-'));
const DISK = join(work, 'aegisbackup');
mkdirSync(DISK);
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

let passed = 0;
const step = async (name, fn) => {
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) { console.error(`  ✗ ${name}`); throw error; }
};

let log = '';
const servers = [];
async function serve(name, port) {
  const base = `http://127.0.0.1:${port}`;
  const proc = spawn(PYTHON, [join(ROOT, 'e2e/serve_sicherung.py')], {
    cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
    env: { ...process.env, HOME: join(work, `home-${name}`), AEGIS_DATA_DIR: join(work, name), AEGIS_PORT: String(port), AEGIS_DEMO_DELAY: '0', AEGIS_E2E_DISK: DISK, AEGIS_E2E_HOST: name },
  });
  servers.push(proc);
  for (const stream of [proc.stdout, proc.stderr]) stream.on('data', (d) => { log += d; });
  for (let i = 0; i < 150; i += 1) {
    try { if ((await fetch(`${base}/api/health`)).ok) return base; } catch { /* not ready yet */ }
    await new Promise((r) => setTimeout(r, 150));
  }
  throw new Error(`${name} did not start`);
}

let browser;
try {
  console.log('Ægis backups');
  const base = await serve('aegis-pi', PORT);
  browser = await chromium.launch();
  const errors = [];
  const open = async (options) => {
    const context = await browser.newContext({ colorScheme: 'dark', locale: 'de-DE', ...options });
    const page = await context.newPage();
    page.on('pageerror', (error) => errors.push(error.message));
    return { context, page };
  };
  const { context, page } = await open({ viewport: { width: 1440, height: 1000 }, deviceScaleFactor: 2 });
  const shot = async (target, name) => {
    await target.waitForTimeout(450);
    await target.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled' });
  };
  let code = '';

  await step('Setting up: pick the disk, the code appears once and has to be noted', async () => {
    assert.equal((await context.request.post(`${base}/api/auth/setup`, { data: ADMIN })).status(), 200);
    await context.request.put(`${base}/api/settings`, { data: { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' } });
    await context.request.post(`${base}/api/kb`, { data: { name: 'Handbuch', roles: ['admin'] } });
    await page.goto(`${base}/#/einstellungen?tab=sicherung`);
    await page.locator('.backup-disks li', { hasText: DISK }).waitFor();
    await shot(page, '1350-backup-choose-disk');
    await page.getByRole('button', { name: 'Diese Platte nehmen' }).click();
    code = (await page.locator('.backup-code code').innerText()).trim();
    assert.match(code, /^([A-Z0-9]{4}-){4}[A-Z0-9]{4}$/);
    const done = page.getByRole('dialog').getByRole('button', { name: 'Fertig' });
    assert.ok(await done.isDisabled(), 'the code has to be noted first');
    await page.evaluate(() => { document.querySelector('.backup-code code').textContent = 'ABCD-EFGH-JKLM-NPQR-STUV'; });
    await shot(page, '1351-backup-code');
    await page.getByLabel('Ich habe den Code aufgeschrieben').check();
    await done.click();
    await page.locator('.update-badge', { hasText: 'bereit' }).waitFor();
    assert.ok(!(await page.locator('main').innerText()).includes(code));
  });

  await step('Back up now and run the restore test', async () => {
    await page.getByRole('button', { name: 'Jetzt sichern' }).click();
    await page.locator('.update-badge.ok', { hasText: 'in Ordnung' }).waitFor({ timeout: 60000 });
    await page.getByRole('heading', { name: '1 Sicherung', exact: true }).waitFor();
    await page.getByRole('button', { name: 'Probe jetzt machen' }).click();
    await page.getByText(/bestanden/).first().waitFor({ timeout: 60000 });
    assert.match(await page.locator('.backup-panel').first().innerText(), /Konten: 1, Wissensdatenbanken: 1/);
    await shot(page, '1352-backup-status');
  });

  await step('The written-down code can be checked', async () => {
    await page.getByRole('button', { name: 'Code prüfen' }).click();
    const dialog = page.getByRole('dialog');
    await dialog.getByRole('textbox').fill('AAAA-AAAA-AAAA-AAAA-AAAA');
    await dialog.getByRole('button', { name: 'Prüfen', exact: true }).click();
    await dialog.getByText('Der Code passt nicht').waitFor();
    await dialog.getByRole('textbox').fill(code.toLowerCase());
    await dialog.getByRole('button', { name: 'Prüfen', exact: true }).click();
    await dialog.getByText('Der Code passt.').waitFor();
    await page.keyboard.press('Escape');
  });

  await step('An unplugged disk is said plainly, plugging it in is enough', async () => {
    renameSync(DISK, `${DISK}-away`);
    await page.reload();
    await page.locator('.update-badge.warn', { hasText: 'Platte fehlt' }).waitFor();
    assert.ok(!existsSync(DISK));
    await shot(page, '1353-backup-disk-missing');
    renameSync(`${DISK}-away`, DISK);
    await page.reload();
    await page.locator('.update-badge.ok').waitFor();
  });

  await step('Phone: the backup page fits', async () => {
    const { context: phoneContext, page: phone } = await open({ ...devices['iPhone 13'], viewport: { width: 402, height: 874 }, storageState: await context.storageState() });
    await phone.goto(`${base}/#/einstellungen?tab=sicherung`);
    await phone.locator('.update-badge.ok').waitFor();
    assert.ok(await phone.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), 'no sideways scrolling');
    await phone.locator('.backup-panel').first().evaluate((el) => window.scrollTo(0, el.getBoundingClientRect().top + window.scrollY - 90));
    await shot(phone, '1354-backup-phone');
    await phoneContext.close();
  });

  await step('A new, empty Ægis restores the backup from the first-setup page', async () => {
    const fresh = await serve('new-pi', PORT + 1);
    const { page: first } = await open({ viewport: { width: 1200, height: 900 }, deviceScaleFactor: 2 });
    await first.goto(fresh);
    await first.getByRole('button', { name: 'Sicherung einspielen' }).click();
    await first.locator('.backup-found label', { hasText: 'aegis-pi' }).waitFor();
    await first.getByLabel('Sicherungs-Code').fill('AAAA-AAAA-AAAA-AAAA-AAAA');
    await first.getByRole('button', { name: 'Einspielen', exact: true }).click();
    await first.locator('.form-error:visible').waitFor();
    await first.getByLabel('Sicherungs-Code').fill('ABCD-EFGH-JKLM-NPQR-STUV');
    await first.locator('.form-error').evaluate((el) => { el.hidden = true; });
    await shot(first, '1355-restore-on-new-device');
    await first.getByLabel('Sicherungs-Code').fill(code);
    await first.getByRole('button', { name: 'Einspielen', exact: true }).click();
    await first.getByLabel('E-Mail').fill(ADMIN.email, { timeout: 60000 });
    await first.getByLabel('Passwort').fill(ADMIN.password);
    await first.getByRole('button', { name: 'Anmelden' }).click();
    await first.locator('.sidebar').waitFor();
    await first.goto(`${fresh}/#/einstellungen?tab=sicherung`);
    await first.locator('.update-badge', { hasText: 'bereit' }).waitFor();
    assert.equal(readdirSync(join(DISK, 'Aegis-Sicherung')).length, 2, 'the new device goes on in a folder of its own');
  });

  assert.deepEqual(errors, [], `Browser errors: ${errors.join(' | ')}`);
  console.log(`\n${passed} steps passed.`);
} catch (error) {
  console.error(error, log.slice(-3000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  servers.forEach((proc) => proc.kill());
  rmSync(work, { recursive: true, force: true });
}
