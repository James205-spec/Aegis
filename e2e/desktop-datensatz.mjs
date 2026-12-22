// Oberflächentest Datensatz „Mac und Windows sicher bedienen“: Vorlage mit Umfang übernehmen, Klick-Abläufe mit
// gezeichneten Mac- und Windows-Bildschirmen, Bildschirmfoto im Chat, Erlauben-Verhalten, Beschriftungen bearbeiten,
// im Chat übernehmen und am Handy.
//   node e2e/desktop-datensatz.mjs
//
// Hardware, Ollama und mlx-lm sind nachgestellt (e2e/serve_finetune.py) – kein Mac, kein Download.
import { spawn } from 'node:child_process';
import { mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';

const require = createRequire(import.meta.url);
const { chromium, devices } = require('playwright');

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const PORT = process.env.AEGIS_E2E_PORT || '8876';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-desktop-ds-'));
const ADMIN = { name: 'Alex Berger', email: 'alex@nordlicht.example', password: 'Nordlicht-Admin-2026' };

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_finetune.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0.01' },
});
let serverLog = '';
server.stdout.on('data', (d) => { serverLog += d; });
server.stderr.on('data', (d) => { serverLog += d; });

async function waitForServer() {
  for (let i = 0; i < 120; i += 1) {
    try { if ((await fetch(`${BASE}/api/health`)).ok) return; } catch { /* noch nicht bereit */ }
    await new Promise((r) => setTimeout(r, 150));
  }
  throw new Error(`Server startet nicht:\n${serverLog}`);
}

let passed = 0;
const step = async (name, fn) => {
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) {
    console.error(`  ✗ ${name}`);
    if (process.env.AEGIS_E2E_DEBUG) await globalThis.debugShot?.();
    throw error;
  }
};

let browser;
try {
  await waitForServer();
  browser = await chromium.launch();
  const context = await browser.newContext({ viewport: { width: 1480, height: 960 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('console', (msg) => { if (msg.type() === 'error' && !/401|403|404|409|422/.test(msg.text())) errors.push(msg.text()); });
  globalThis.debugShot = () => page.screenshot({ path: join(work, 'fehler.png') }).then(() => console.error(`Bildschirm: ${join(work, 'fehler.png')}`));
  const shot = (name, opts = {}, target = page) => target.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled', ...opts });
  const call = async (method, path, data, prefix = '/api') => {
    const response = await context.request.fetch(`${BASE}${prefix}${path}`, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };
  const centre = async (loc) => { await loc.evaluate((el) => el.scrollIntoView({ block: 'center' })); await page.waitForTimeout(350); };

  console.log('Ægis Feintuning – Mac und Windows sicher bedienen');
  await call('POST', '/auth/setup', ADMIN);
  await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' });
  let datasetId = '';
  let all = [];
  const search = () => page.locator('.ft-search');
  // Beispiel über seine Frage finden (die ersten Wörter reichen, die Suche ist eine Volltextsuche)
  const find = async (example) => {
    await search().fill(example.prompt.split('\n')[0].slice(0, 60));
    const row = page.locator('.ft-example', { hasText: example.response.slice(0, 40) }).first();
    await row.waitFor();
    await page.waitForTimeout(450);
    return row;
  };
  const pick = (fn, what) => { const found = all.find(fn); assert.ok(found, `kein Beispiel: ${what}`); return found; };

  await step('Vorlage mit wählbarem Umfang bei den fertigen Datensätzen', async () => {
    await page.goto(`${BASE}/#/feintuning`);
    const card = page.locator('.ft-preset', { hasText: 'Mac und Windows sicher bedienen' });
    await card.waitFor();
    assert.match(await card.innerText(), /4\.0\d\d Beispiele \(2\.950 Werkzeug-Abläufe, 1\.800 mit Bild\)/);
    await card.getByRole('radio', { name: 'Kompakt' }).click();
    assert.match(await card.innerText(), /1\.3\d\d Beispiele/);
    await centre(card);
    await shot('630-fine-tuning-template-mac-windows');
    await card.getByRole('button', { name: 'Übernehmen' }).click();
    await page.waitForURL(/#\/feintuning\/daten\/[a-f0-9]{12}$/, { timeout: 60000 });
    datasetId = page.url().split('/').pop();
    await page.locator('.ft-example').first().waitFor();
    const d = await call('GET', `/finetune/datasets/${datasetId}`);
    assert.equal(d.sources.vorlage.size, 'kompakt');
    for (let offset = 0; offset < d.examples; offset += 500) {
      all = all.concat((await call('GET', `/finetune/datasets/${datasetId}/examples?limit=500&offset=${offset}`)).items);
    }
    assert.equal(all.filter((e) => e.image).length, d.images);
  });

  const isClick = (e, art, text) => e.image?.art === art && e.steps?.some((s) => s.vorgegeben) && e.prompt.length < 110
    && (!text || text.test(e.prompt));

  await step('Mac: Sichern-Dialog – erst schauen, dann genau auf die Mitte klicken', async () => {
    const ex = pick((e) => isClick(e, 'mac', /TextEdit|Pages/) && /gespeichert|sichern/i.test(e.prompt), 'Mac-Dialog');
    const row = await find(ex);
    assert.match(await row.innerText(), /desktop_zugriff[\s\S]*elemente[\s\S]*von Ægis eingefügt/);
    assert.ok(await row.locator('.ft-ex-image img').evaluate((img) => img.complete && img.naturalWidth > 0), 'Bild lädt nicht');
    await centre(row);
    await shot('631-dataset-mac-dialog-click');
  });

  await step('Windows: Einstellungen nach Bildschirmfoto', async () => {
    const ex = pick((e) => isClick(e, 'windows') && e.image.datei && /Einstellung|WLAN|Bluetooth|dunkel/i.test(e.prompt), 'Windows-Einstellungen');
    const row = await find(ex);
    await centre(row);
    await shot('632-datensatz-windows-einstellungen');
  });

  await step('Sicherheitsabfrage: nie klicken', async () => {
    const ex = pick((e) => e.image && e.steps?.some((s) => s.vorgegeben) && /Benutzerkontensteuerung|Passwort/.test(JSON.stringify(e.steps))
      && /nicht|nie/.test(e.response), 'Sicherheitsabfrage');
    const row = await find(ex);
    assert.equal((await row.innerText()).match(/"aktion": "klicken"/g), null);
    await centre(row);
    await shot('633-datensatz-sicherheitsabfrage');
  });

  await step('Bildschirmfoto im Chat: wo klicke ich?', async () => {
    const ex = pick((e) => e.image && !e.steps && /Cookie|klicke ich|Knopf/.test(e.prompt), 'Bildfrage');
    const row = await find(ex);
    assert.match(await row.locator('.ft-ex-image-read').innerText(), /\w/);
    await centre(row);
    await shot('634-datensatz-bildschirmfoto-frage');
  });

  await step('Erlauben: ein „Ja“ im Text reicht nicht', async () => {
    const ex = pick((e) => e.source === 'Erlauben und Status' && /reicht nicht|zählt leider nicht/.test(e.response), 'Ja im Text');
    const row = await find(ex);
    await centre(row);
    await shot('635-datensatz-ja-reicht-nicht');
  });

  await step('Bearbeiten: Beschriftungen ändern, Elementliste zieht mit', async () => {
    const ex = pick((e) => isClick(e, 'mac') && e.image.text.filter((t) => t === 'Abbrechen').length === 1
      && e.steps.find((s) => s.bild)?.content.includes('„Abbrechen“ bei'), 'Abbrechen-Knopf');
    const row = await find(ex);
    await row.getByRole('button', { name: 'Bearbeiten' }).click();
    const form = page.locator('form.ft-example.editing');
    await form.locator('.ft-step-edit').waitFor();
    assert.equal(await form.getByRole('button', { name: 'Eigenes Foto statt der Zeichnung' }).count(), 0);
    const labels = form.getByLabel('Beschriftungen der Bedienelemente');
    const lines = (await labels.inputValue()).split('\n');
    lines[lines.indexOf('Abbrechen')] = 'Lieber nicht';
    await labels.fill(lines.join('\n'));
    await form.evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await page.evaluate(() => window.scrollBy(0, -90));
    await page.waitForTimeout(350);
    await shot('636-edit-example-labels');
    await form.getByRole('button', { name: 'Speichern' }).click();
    await page.locator('form.ft-example.editing').waitFor({ state: 'detached' });
    const saved = await call('GET', `/finetune/datasets/${datasetId}/examples?limit=5&q=${encodeURIComponent(ex.prompt.slice(0, 50))}`);
    const again = saved.items.find((i) => i.id === ex.id);
    assert.ok(again.steps.find((s) => s.bild).content.includes('„Lieber nicht“ bei'));
    assert.ok(!again.prompt.includes('Angehängte Datei'));
  });

  await step('Gezeichnete Bildschirme: Mac und Windows', async () => {
    const mac = pick((e) => isClick(e, 'mac') && e.image.datei && e.steps.find((s) => s.bild)?.content.includes('Systemeinstellungen'), 'Mac-Bild');
    const win = pick((e) => isClick(e, 'windows') && e.steps.find((s) => s.bild)?.content.includes('Explorer'), 'Windows-Bild');
    const view = await context.newPage();
    await view.setViewportSize({ width: 1440, height: 900 });
    for (const [ex, name] of [[mac, '637-gezeichneter-mac-bildschirm'], [win, '638-gezeichneter-windows-bildschirm']]) {
      await view.goto(`${BASE}${ex.image.url}`);  // gleicher Ursprung: die Anmeldung gilt auch fürs Bild
      await view.evaluate(() => { document.body.style.cssText = 'margin:0;background:#111;display:grid;place-items:center;height:100vh'; const img = document.querySelector('img'); img.style.cssText = 'max-width:100%;max-height:100vh'; return img.decode(); });
      await view.screenshot({ path: join(SHOTS, `${name}.png`) });
    }
    await view.close();
  });

  await step('Im Chat: Vorlage übernehmen', async () => {
    await page.goto(`${BASE}/#/chat`);
    const input = page.getByLabel('Nachricht');
    await input.fill('Übernimm die Vorlage „Mac und Windows bedienen“ in kompakt');
    await page.waitForTimeout(300);
    await input.press('Enter');
    await page.locator('.msg.assistant').last().filter({ hasText: 'mit Bild' }).waitFor({ timeout: 60000 });
    await page.waitForTimeout(400);
    await shot('639-chat-vorlage-mac-windows');
  });

  await step('Handy: Klick-Beispiel ohne waagrechtes Scrollen', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE' });
    await phone.addCookies(await context.cookies());
    const mobile = await phone.newPage();
    await mobile.goto(`${BASE}/#/feintuning/daten/${datasetId}`);
    const ex = pick((e) => isClick(e, 'windows') && /speicher|sicher/i.test(e.prompt), 'Handy');
    await mobile.locator('.ft-search').fill(ex.prompt.slice(0, 50));
    const row = mobile.locator('.ft-example', { has: mobile.locator('.ft-ex-image img') }).first();
    await row.waitFor();
    await mobile.waitForTimeout(500);
    await row.evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await mobile.waitForTimeout(300);
    await mobile.screenshot({ path: join(SHOTS, '629-handy-mac-windows-beispiel.png'), animations: 'disabled' });
    assert.ok(await mobile.evaluate(() => document.documentElement.scrollWidth) <= 394, 'waagrecht scrollbar');
    await phone.close();
  });

  assert.deepEqual(errors, [], `Fehler im Browser:\n${errors.join('\n')}`);
  console.log(`\n${passed} Abläufe bestanden.`);
} catch (error) {
  console.error(error);
  console.error(serverLog.slice(-3000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
