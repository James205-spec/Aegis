// UI test "Hardware-Check and Modellordner" (2026-12-15): scan the computer, which local models fit and how fast,
// download through Ollama; open the model folder in Explorer, drop a model in, take it over into Ollama.
//   node e2e/modellordner.mjs
//
// Windows PC with RTX 4070 Ti, Ollama, Explorer and the model files are simulated (e2e/serve_modellordner.py).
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
const PORT = process.env.AEGIS_E2E_PORT || '8846';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-modellordner-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_modellordner.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0.01', AEGIS_BACKGROUND: '0' },
});
let serverLog = '';
server.stdout.on('data', (d) => { serverLog += d; });
server.stderr.on('data', (d) => { serverLog += d; });

async function waitForServer() {
  for (let i = 0; i < 150; i += 1) {
    try { if ((await fetch(`${BASE}/api/health`)).ok) return; } catch { /* not ready yet */ }
    await new Promise((r) => setTimeout(r, 150));
  }
  throw new Error(`Server does not start:\n${serverLog}`);
}

let passed = 0;
const step = async (name, fn) => {
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) { console.error(`  ✗ ${name}`); throw error; }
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
  const shot = async (name, full = false) => {
    await page.mouse.move(5, 5);
    await page.waitForTimeout(350);
    await page.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled', fullPage: full });
  };
  const call = async (method, path, data) => {
    const response = await context.request.fetch(`${BASE}${path.startsWith('/e2e') ? '' : '/api'}${path}`, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };

  console.log('Ægis Hardware-Check und Modellordner');
  await call('POST', '/auth/setup', ADMIN);
  await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' });

  await step('Labor zeigt beide neuen Seiten', async () => {
    await page.goto(`${BASE}/#/labor`);
    await page.locator('.labor-card', { hasText: 'Hardware-Check' }).waitFor();
    await page.locator('.labor-card', { hasText: 'Modellordner' }).waitFor();
  });

  await step('Hardware-Check: scannt den PC, zeigt Komponenten und Empfehlung', async () => {
    await page.locator('.labor-card', { hasText: 'Hardware-Check' }).click();
    await page.getByRole('heading', { name: 'Hardware-Check', exact: true }).waitFor();
    await page.getByRole('button', { name: 'Jetzt scannen' }).click();
    await page.locator('.hw-steps li.done').nth(2).waitFor();
    await shot('231-hardware-check-scannt');
    await page.locator('.hw-steps').waitFor({ state: 'detached', timeout: 10000 });
    const tiles = await page.locator('.hw-tiles').innerText();
    assert.match(tiles, /RTX 4070 Ti/);
    assert.match(tiles, /32 GB/);
    assert.match(tiles, /läuft · 0\.12\.6/);
    assert.match(await page.locator('.hw-best').innerText(), /Empfehlung für diesen Rechner[\s\S]*Wörter\/s[\s\S]*200 Wörtern/i);
    await page.waitForFunction(() => !document.querySelector('#toasts .toast'), null, { timeout: 15000 });
    await shot('230-hardware-check');
  });

  await step('Hardware-Check: Modelle nach Tempo, Passt-nicht aufklappbar', async () => {
    const groups = page.locator('.hw-group-head .lk-rating');
    assert.ok(await groups.count() >= 2);
    assert.equal(await groups.first().innerText(), 'Läuft flüssig');
    const fast = page.locator('.hw-group').first().locator('.hw-row').first();
    assert.match(await fast.innerText(), /≈ \d+ Wörter\/s auf der Grafik/);
    await page.locator('.hw-nofit summary').click();
    assert.match(await page.locator('.hw-nofit .hw-row').first().innerText(), /Braucht ≈ [\d,]+ GB – nutzbar sind 12 GB/);
    await page.locator('.hw-nofit summary').click();
    await page.locator('.hw-models').scrollIntoViewIfNeeded();
    await page.evaluate(() => window.scrollBy(0, -80));
    await shot('232-hardware-check-models');
  });

  await step('Hardware-Check: Download über Ollama', async () => {
    const row = page.locator('.hw-row', { hasText: 'gemma3:4b' }).first();
    await row.getByRole('button', { name: 'Über Ollama laden' }).click();
    await row.locator('.lk-have').waitFor({ timeout: 20000 });
    const installed = await call('GET', '/lokal');
    assert.ok(installed.installed.some((m) => m.name === 'gemma3:4b'));
  });

  await step('Modellordner: Ordner, Eingang mit Dateien, Modelle in Ollama', async () => {
    await page.goto(`${BASE}/#/lokal/ordner`);
    await page.getByRole('heading', { name: 'Modellordner', exact: true }).waitFor();
    await page.locator('.mo-runtime.ok', { hasText: 'Ollama 0.12.6 läuft' }).waitFor();
    const inbox = page.locator('.mo-section').first();
    assert.match(await inbox.locator('.mo-path code').innerText(), /Ægis Modelle$/);
    await inbox.locator('.mo-entry', { hasText: 'Mistral-Nemo-Instruct-12B-Q4_K_M.gguf' }).locator('.badge', { hasText: 'Neu' }).waitFor();
    await inbox.locator('.mo-entry', { hasText: 'Phi-4-mini-Q5_K_M.gguf' }).locator('.badge', { hasText: 'In Ollama' }).waitFor();
    assert.match(await inbox.locator('.mo-entry', { hasText: 'Qwen3-1.7B-Firmenwissen' }).innerText(), /Safetensors, 3 Dateien/);
    await shot('233-model-folder');
  });

  await step('Modellordner: „Im Explorer öffnen“ öffnet Eingang, Ollama-Ordner und die Modelldatei', async () => {
    await page.locator('.mo-section').first().getByRole('button', { name: 'Im Explorer öffnen' }).click();
    await page.locator('.mo-section').nth(1).getByRole('button', { name: 'Im Explorer öffnen' }).click();
    await page.locator('.mo-entry', { hasText: 'qwen3:8b' }).getByRole('button', { name: 'Im Explorer zeigen' }).click();
    await page.waitForTimeout(300);
    const opened = await call('GET', '/e2e/geoeffnet');
    assert.equal(opened.length, 3);
    assert.match(opened[0][1], /Ægis Modelle$/);
    assert.match(opened[1][1], /ollama[\\/]models$/);
    assert.match(opened[2][1], /^\/select,.*blobs[\\/]sha256-/);
  });

  await step('Modellordner: Datei hineinziehen (Drag & Drop) und in Ollama übernehmen', async () => {
    const gguf = join(work, 'Llama-3.2-1B-Instruct-Q8_0.gguf');
    writeFileSync(gguf, Buffer.concat([Buffer.from('GGUF\x03\x00\x00\x00'), Buffer.alloc(4096)]));
    await page.locator('.mo-drop input[type=file]').setInputFiles(gguf);
    const entry = page.locator('.mo-entry', { hasText: 'Llama-3.2-1B-Instruct-Q8_0.gguf' });
    await entry.waitFor({ timeout: 10000 });
    await call('POST', '/lokal/ordner/auto', { on: false });
    await page.reload();
    const button = page.locator('.mo-entry', { hasText: 'Llama-3.2-1B-Instruct-Q8_0.gguf' }).getByRole('button', { name: 'Übernehmen' });
    await button.waitFor({ timeout: 15000 });
    await button.click();
    const dialog = page.locator('.modal');
    await dialog.waitFor();
    await dialog.locator('input').fill('Llama Büro');
    await shot('234-model-folder-take-over');
    await dialog.getByRole('button', { name: 'Übernehmen' }).click();
    await page.locator('.mo-entry', { hasText: 'Llama-3.2-1B-Instruct-Q8_0.gguf' }).locator('.badge', { hasText: 'In Ollama' }).waitFor({ timeout: 15000 });
    await page.locator('.mo-entry', { hasText: 'llama-buero:latest' }).first().waitFor({ timeout: 15000 });
    const data = await call('GET', '/lokal/ordner');
    assert.ok(data.installed.some((m) => m.name === 'llama-buero:latest' && m.label === 'Llama Büro' && m.imported));
  });

  await step('Modellordner: Download über Ollama', async () => {
    const library = page.locator('.mo-section').nth(2);
    await library.locator('input').fill('mistral:7b');
    await library.getByRole('button', { name: 'Laden' }).click();
    await library.locator('.mo-entry', { hasText: 'mistral:7b' }).waitFor();
    await page.locator('.mo-section').nth(1).scrollIntoViewIfNeeded();
    await shot('235-modellordner-modelle-und-download', true);
  });

  await step('Handy: beide Seiten ohne seitliches Scrollen', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE' });
    await phone.addCookies(await context.cookies());
    const mobile = await phone.newPage();
    for (const [hash, name, ready] of [['#/lokal/hardware', '236-handy-hardware-check', '.hw-best'], ['#/lokal/ordner', '237-handy-modellordner', '.mo-entry']]) {
      await mobile.goto(`${BASE}/${hash}`);
      await mobile.locator(ready).first().waitFor();
      await mobile.waitForTimeout(400);
      await mobile.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled' });
      const overflow = await mobile.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
      assert.ok(overflow <= 1, `${hash} ist ${overflow}px zu breit`);
    }
    await phone.close();
  });

  await step('Keine Fehler in der Konsole', async () => {
    assert.deepEqual(errors, []);
  });
  console.log(`\n${passed} Schritte bestanden.`);
} catch (error) {
  console.error(error);
  console.error(serverLog.slice(-4000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
