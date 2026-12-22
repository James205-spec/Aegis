// Oberflächentest „Lokal oder per API indexieren“ (2026-11-28): je Wissensdatenbank wählbar, Vorschlag
// Qwen3-Embedding, Umstellen indexiert neu, Fragen zu „nur lokal“-Datenbanken beantwortet das lokale Modell.
//   node e2e/indexierung.mjs   → Screenshots 690–696
// Ollama (MacBook Pro M3 Pro) und die Mistral-API sind nachgestellt (e2e/serve_indexierung.py) – kein Netz nötig.
import { spawn } from 'node:child_process';
import { mkdtempSync, mkdirSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';

const require = createRequire(import.meta.url);
const { chromium, devices } = require('playwright');

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const PORT = process.env.AEGIS_E2E_PORT || '8873';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-indexierung-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };
const SECRET = 'Der Tresorcode im Lager lautet 4711-Kranich. Er wird jedes Quartal von der Lagerleitung geändert und nur mündlich weitergegeben.\n\nSchlüssel für das Rolltor liegen im Tresor.';

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_indexierung.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0.01',
    AEGIS_BACKGROUND: '0', AEGIS_CHAT_DELAY: '0.2' },
});
let serverLog = '';
server.stdout.on('data', (d) => { serverLog += d; });
server.stderr.on('data', (d) => { serverLog += d; });

async function waitForServer() {
  for (let i = 0; i < 150; i += 1) {
    try { if ((await fetch(`${BASE}/api/health`)).ok) return; } catch { /* noch nicht bereit */ }
    await new Promise((r) => setTimeout(r, 150));
  }
  throw new Error(`Server startet nicht:\n${serverLog}`);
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
  const shot = async (name, target = page) => {
    await page.mouse.move(5, 5);
    await page.waitForTimeout(350);
    await target.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled' });
  };
  const call = async (method, path, data) => {
    const response = await context.request.fetch(`${BASE}/api${path}`, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };
  const cloud = async () => (await context.request.get(`${BASE}/test/cloud`)).json();
  const quiet = () => page.waitForFunction(() => !document.querySelector('#toasts .toast'), null, { timeout: 15000 });
  const askChat = async (text) => {
    const count = await page.locator('.msg.assistant').count();
    await page.getByLabel('Nachricht').fill(text);
    await page.getByLabel('Nachricht').press('Enter');
    await page.waitForFunction((n) => document.querySelectorAll('.msg.assistant').length > n && !document.querySelector('.msg.assistant.live')
      && document.querySelectorAll('.msg.assistant .msg-meta').length > n, count, { timeout: 30000 });
    return page.locator('.msg.assistant').last();
  };
  const waitIndexed = async (kbId) => {
    for (let i = 0; i < 200; i += 1) {
      const docs = (await call('GET', `/kb/${kbId}/documents`)).documents;
      if (docs.length && docs.every((d) => d.status === 'indexiert')) return docs;
      await page.waitForTimeout(100);
    }
    throw new Error('Indexierung nicht fertig');
  };

  console.log('Ægis Wissen: lokal oder per API indexieren');
  await call('POST', '/auth/setup', ADMIN);
  await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', mistral_api_key: 'mistral-test-key', llm_provider: 'mistral',
    llm_model: 'mistral-large-latest', embed_provider: 'mistral', embed_model: 'mistral-embed' });
  await call('POST', '/lokal/modus', { mode: 'lokal', model: 'qwen3:8b' });  // lokales Chat-Modell merken …
  await call('POST', '/lokal/modus', { mode: 'standard' });                  // … und zurück zur API

  await step('Lokale KI: Qwen3-Embedding wird passend zum Mac vorgeschlagen', async () => {
    await page.goto(`${BASE}/#/lokal`);
    const card = page.locator('.embed-card');
    await card.waitFor();
    const rec = card.locator('.embed-item.rec');
    assert.match(await rec.innerText(), /Qwen3-Embedding 4B/);
    assert.match(await rec.innerText(), /Vorschlag/i);
    await card.scrollIntoViewIfNeeded();
    await page.evaluate(() => window.scrollBy(0, -90));
    await shot('690-lokale-ki-embedding-vorschlag');
  });

  let kbId;
  await step('Neue Datenbank: „Nur lokal“ mit Vorschlag und Laden-Knopf', async () => {
    await page.goto(`${BASE}/#/wissen`);
    await page.getByRole('button', { name: 'Neue Wissensdatenbank' }).click();
    const dialog = page.locator('.modal');
    await dialog.getByLabel('Name', { exact: true }).fill('Lager');
    await dialog.getByLabel('Beschreibung', { exact: true }).fill('Inventur, Tresor und Schlüssel – bleibt im Haus.');
    await dialog.getByRole('radio', { name: 'Nur lokal' }).click();
    const rec = dialog.locator('.embed-rec');
    await rec.waitFor();
    assert.match(await rec.innerText(), /Vorschlag: Qwen3-Embedding 4B/);
    assert.equal(await dialog.getByLabel('Lokales Embedding-Modell').inputValue(), 'qwen3-embedding:4b');
    await dialog.locator('.modal-body, .modal-content').first().evaluate((el) => { el.scrollTop = el.scrollHeight; }).catch(() => {});
    await shot('691-wissen-neu-nur-lokal-vorschlag');
    await rec.getByRole('button', { name: /laden/ }).click();
    await quiet();
    for (let i = 0; i < 100; i += 1) {
      if ((await call('GET', '/kb/embeddings')).installed.some((m) => m.name === 'qwen3-embedding:4b')) break;
      await page.waitForTimeout(100);
    }
    await dialog.getByRole('button', { name: 'Anlegen' }).click();
    await page.waitForURL(/#\/wissen\/[0-9a-f]+/);
    kbId = page.url().split('/').pop();
    const kb = (await call('GET', `/kb/${kbId}/documents`)).kb;
    assert.equal(kb.indexing, 'lokal');
    assert.equal(kb.embed_model, 'qwen3-embedding:4b');
  });

  await step('Datenbank „Lager“ indexiert lokal – nichts geht an Mistral', async () => {
    const form = new FormData();
    form.append('files', new Blob([SECRET], { type: 'text/plain' }), 'Lager-Inventur.txt');
    const response = await context.request.post(`${BASE}/api/kb/${kbId}/documents`, { multipart: { files: { name: 'Lager-Inventur.txt', mimeType: 'text/plain', buffer: Buffer.from(SECRET) } }, headers: { Origin: BASE } });
    assert.ok(response.ok(), await response.text());
    await waitIndexed(kbId);
    const seen = await cloud();
    assert.ok(seen.embeds.some((e) => e.model === 'qwen3-embedding:4b'), 'lokal eingebettet');
    assert.ok(!JSON.stringify(seen.cloud).includes('4711'), 'nichts an Mistral');
    await page.goto(`${BASE}/#/wissen/${kbId}`);
    await page.reload();
    await page.getByText('Lokal indexiert: qwen3-embedding:4b').waitFor();
    await page.getByText('Lager-Inventur.txt').first().waitFor();
    await shot('692-wissen-datenbank-nur-lokal');
  });

  await step('Chat über die API: Frage zum Lager beantwortet das lokale Modell', async () => {
    await page.goto(`${BASE}/#/chat`);
    await page.getByLabel('Nachricht').waitFor();
    const answer = await askChat('Was steht im Lager zum Tresorcode?');
    const line = answer.locator('.privacy-line');
    await line.waitFor();
    assert.match(await line.innerText(), /Lokal beantwortet/);
    assert.match(await answer.innerText(), /4711/);
    const meta = await answer.locator('.msg-meta').innerText();
    assert.match(meta, /Qwen 3 8B|qwen3:8b/);
    const seen = await cloud();
    assert.ok(!JSON.stringify(seen.cloud).includes('4711'), 'Tresorcode nie an Mistral');
    assert.ok(!seen.cloud.some((c) => c.path.endsWith('/chat/completions')), 'keine Chat-Anfrage an Mistral');
    await shot('693-chat-lokal-beantwortet');
  });

  await step('Andere Frage bleibt bei Mistral, „Lager“ ausgeblendet', async () => {
    await page.locator('a.new-chat').click();  // neues Gespräch: das „Lager“ von eben ist nicht mehr im Blick
    await page.getByLabel('Nachricht').waitFor();
    await page.waitForFunction(() => !document.querySelectorAll('.msg.assistant').length);
    const answer = await askChat('Schreib mir einen kurzen Gruß an das Team zum Wochenende.');
    assert.match(await answer.innerText(), /Liebes Team/);
    assert.match(await answer.locator('.msg-meta').innerText(), /mistral/i);
    assert.match(await answer.locator('.privacy-line').innerText(), /bleibt lokal/);
    const seen = await cloud();
    const chats = seen.cloud.filter((c) => c.path.endsWith('/chat/completions'));
    assert.ok(chats.length >= 1);
    assert.ok(!JSON.stringify(chats).includes('4711') && !JSON.stringify(chats).includes('Lager-Inventur'), 'Inhalt bleibt lokal');
    await shot('694-chat-api-lokale-db-ausgeblendet');
  });

  await step('Umstellen auf API fragt nach und indexiert neu', async () => {
    await page.goto(`${BASE}/#/wissen/${kbId}`);
    await page.getByRole('button', { name: 'Bearbeiten' }).click();
    const dialog = page.locator('.modal').first();
    await dialog.getByRole('radio', { name: 'Über die API' }).click();
    await dialog.getByRole('button', { name: 'Speichern' }).click();
    const confirm = page.locator('.modal').last();
    await confirm.getByText('Neu indexieren?').waitFor();
    assert.match(await confirm.innerText(), /wieder über die API/);
    await shot('695-wissen-umstellen-neu-indexieren');
    await confirm.getByRole('button', { name: 'Abbrechen' }).click();
  });

  await step('Handy: Wissensdatenbanken mit „nur lokal“', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 13'], colorScheme: 'dark', locale: 'de-DE', storageState: await context.storageState() });
    const p = await phone.newPage();
    await p.goto(`${BASE}/#/wissen`);
    await p.locator('.tag.local').first().waitFor();
    await p.waitForTimeout(400);
    await p.screenshot({ path: join(SHOTS, '696-handy-wissen-nur-lokal.png'), animations: 'disabled' });
    await phone.close();
  });

  assert.deepEqual(errors, [], `Fehler im Browser: ${errors.join(' | ')}`);
  console.log(`${passed} Schritte bestanden`);
} catch (error) {
  console.error(error);
  console.error(serverLog.slice(-4000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
