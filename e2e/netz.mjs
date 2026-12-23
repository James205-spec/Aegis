// Browser test of the knowledge net: page (graph, details, search, filters, forces, time lapse, list), what the chat remembers,
// the start page widget, and the phone.
//   node e2e/netz.mjs   → screenshots 1610–1619
// People and companies are invented (e2e/serve_netz.py), no network needed.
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
const PORT = process.env.AEGIS_E2E_PORT || '8996';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = process.env.AEGIS_SHOTS || join(ROOT, 'docs/screenshots');
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_netz.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(mkdtempSync(join(tmpdir(), 'aegis-netz-')), 'data'), AEGIS_PORT: PORT,
    AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0', AEGIS_BACKGROUND: '0' },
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
  const context = await browser.newContext({ viewport: { width: 1480, height: 940 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
  const page = await context.newPage();
  const errors = [];
  const watch = (p) => {
    p.on('pageerror', (error) => errors.push(error.message));
    p.on('console', (msg) => { if (msg.type() === 'error' && !/401|403|404|409|422/.test(msg.text())) errors.push(msg.text()); });
  };
  page.setDefaultTimeout(12000);
  watch(page);
  const shot = async (name, p = page) => { await p.waitForTimeout(400); await p.screenshot({ path: join(SHOTS, `${name}.png`) }); };
  const graphState = (p = page) => p.evaluate(() => document.querySelector('.nz-graph').graph.state());
  const rest = (p = page) => p.waitForFunction(() => { const net = document.querySelector('.nz-graph')?.graph; return net?.state().resting && Number.isFinite(net.where('ich')?.x); }, null, { timeout: 25000 });
  const idOf = (name, p = page) => p.evaluate(async (wanted) => (await (await fetch('/api/netz')).json()).nodes.find((n) => n.name === wanted)?.id, name);
  const where = (id, p = page) => p.evaluate((x) => document.querySelector('.nz-graph').graph.where(x), id);
  const clickNode = async (name) => { const at = await where(await idOf(name)); await page.mouse.click(at.x, at.y); };
  const title = (name, p = page) => p.locator('.nz-side h2', { hasText: name }).waitFor();
  const dialog = () => page.locator('.modal').last();

  await step('page opens from the sidebar, the net settles and then stands still', async () => {
    assert.ok((await context.request.post(`${BASE}/api/auth/setup`, { data: ADMIN })).ok());
    assert.ok((await context.request.put(`${BASE}/api/settings`, { data: { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' } })).ok());
    assert.ok((await context.request.post(`${BASE}/e2e/netz`)).ok());
    await page.goto(`${BASE}/#/chat`);
    await page.locator('.nav-item[data-nav="netz"]').click();
    await page.getByRole('heading', { level: 1, name: 'Wissensnetz' }).waitFor();
    await page.locator('.nz-chip[data-kind="person"]', { hasText: '9' }).waitFor();
    await rest();
    const state = await graphState();
    assert.ok(state.nodes > 60 && state.edges > 90, JSON.stringify(state));
    await page.mouse.move(700, 60);
    await shot('1610-knowledge-net');
  });

  await step('a click on a person shows facts, the conversation behind them and all connections', async () => {
    await clickNode('Jonas Behrend');
    await title('Jonas Behrend');
    await page.locator('.nz-fact', { hasText: 'Baut die neue Theke' }).locator('a', { hasText: 'Theke und Möbel' }).waitFor();
    await page.locator('.nz-link', { hasText: 'Ida Behrend' }).getByText('Vater von').waitFor();
    await page.locator('.nz-link', { hasText: 'Du' }).getByText('Bruder').waitFor();
    assert.match(page.url(), /#\/netz\?k=k%3A/);
    await page.waitForTimeout(900);
    await shot('1611-knowledge-net-person');
  });

  await step('surroundings: only neighbours up to the chosen depth', async () => {
    const all = (await graphState()).nodes;
    await page.locator('[data-depth="1"]').click();
    const one = (await graphState()).nodes;
    await page.locator('[data-depth="2"]').click();
    const two = (await graphState()).nodes;
    assert.ok(one >= 5 && one < two && two < all, `${one} ${two} ${all}`);
    await rest();
    await shot('1612-knowledge-net-surroundings');
    await page.locator('[data-depth="0"]').click();
    assert.equal((await graphState()).nodes, all);
  });

  await step('from one entry to the next by the connections', async () => {
    await page.locator('.nz-link', { hasText: 'Café Leuchtfeuer' }).click();
    await title('Café Leuchtfeuer');
    await page.locator('.nz-link', { hasText: 'Tilda Marquardt' }).click();
    await title('Tilda Marquardt');
    await page.goBack().catch(() => {});
    await page.goto(`${BASE}/#/netz?k=${encodeURIComponent(await idOf('Tilda Marquardt'))}`);
    await title('Tilda Marquardt');
  });

  await step('facts: add, change, delete', async () => {
    await page.locator('.nz-add input').fill('Kommt im August zu Besuch.');
    await page.locator('.nz-add button').click();
    const row = page.locator('.nz-fact', { hasText: 'Kommt im August zu Besuch.' });
    await row.getByText('von dir').waitFor();
    await row.getByRole('button').click();
    await page.getByRole('button', { name: 'Angabe ändern' }).click();
    await dialog().locator('textarea').fill('Kommt im September zu Besuch.');
    await dialog().getByRole('button', { name: 'Speichern' }).click();
    const changed = page.locator('.nz-fact', { hasText: 'Kommt im September zu Besuch.' });
    await changed.getByRole('button').click();
    await page.getByRole('button', { name: 'Angabe löschen' }).click();
    await changed.waitFor({ state: 'detached' });
  });

  await step('remember something, link it, merge a double entry, forget it for good', async () => {
    await page.getByRole('button', { name: 'Merken', exact: true }).first().click();
    await dialog().getByLabel('Name').fill('Tilda vom Chor');
    await dialog().getByLabel('Angabe').fill('Singt im Chor.');
    await dialog().getByRole('button', { name: 'Speichern' }).click();
    await title('Tilda vom Chor');
    await page.getByRole('button', { name: 'Verbinden', exact: true }).click();
    await dialog().getByLabel('Beziehung').fill('singt in');
    await dialog().locator('input[type="search"]').fill('kiel');
    await dialog().locator('.nz-hit', { hasText: 'Kiel' }).first().click();
    await page.locator('.nz-link', { hasText: 'Kiel' }).getByText('singt in').waitFor();
    await page.locator('[data-more]').click();
    await page.getByRole('button', { name: 'Mit anderem Eintrag zusammenlegen' }).click();
    await dialog().locator('input[type="search"]').fill('tilda marquardt');
    await dialog().locator('.nz-hit', { hasText: 'Tilda Marquardt' }).click();
    await page.locator('.nz-fact', { hasText: 'Wohnt seit 2024 in Lissabon.' }).waitFor();
    await page.locator('.nz-fact', { hasText: 'Singt im Chor.' }).waitFor();
    assert.equal((await page.evaluate(async () => (await (await fetch('/api/netz')).json()).nodes.filter((n) => /Tilda/.test(n.name) && n.kind === 'person').length)), 1);
    await clickAway();
    await page.locator('.nz-input').first().fill('Dänisch');
    await page.keyboard.press('Enter');
    await title('Dänisch lernen');
    await page.locator('[data-more]').click();
    await page.getByRole('button', { name: 'Vergessen', exact: true }).click();
    await dialog().getByText('Auch künftig nicht mehr automatisch merken').click();
    await dialog().getByRole('button', { name: 'Vergessen', exact: true }).click();
    await page.locator('.nz-side').waitFor({ state: 'hidden' });
    assert.equal(await idOf('Dänisch lernen'), undefined);
  });
  async function clickAway() { await page.locator('.nz-side-head .icon-btn').click(); await page.locator('.nz-side').waitFor({ state: 'hidden' }); }

  await step('search, filters, wheel, dragging and keys', async () => {
    await page.locator('.nz-input').first().fill('lagerhalle');
    await page.locator('.nz-results .nz-hit', { hasText: 'Umbau Lagerhalle' }).waitFor();
    await page.keyboard.press('Escape');
    const before = (await graphState()).nodes;
    await page.locator('.nz-chip[data-kind="dokument"]').click();
    assert.equal(await page.locator('.nz-chip[data-kind="dokument"]').getAttribute('aria-pressed'), 'false');
    assert.ok((await graphState()).nodes < before - 20);
    await page.locator('.nz-chip[data-kind="dokument"]').click();
    await page.locator('[data-tool="fit"]').click();
    await rest();
    const zoom = (await graphState()).zoom;
    await page.mouse.move(800, 500);
    await page.mouse.wheel(0, -400);
    await page.waitForFunction((z) => document.querySelector('.nz-graph').graph.state().zoom > z * 1.1, zoom);
    await page.locator('[data-tool="fit"]').click();
    await rest();
    const id = await idOf('Kiel');
    const from = await where(id);
    await page.mouse.move(from.x, from.y); await page.mouse.down();
    await page.mouse.move(from.x + 40, from.y - 60, { steps: 5 }); await page.mouse.move(from.x + 90, from.y - 120, { steps: 5 });
    const held = await where(id);
    assert.ok(Math.hypot(held.x - from.x - 90, held.y - from.y + 120) < 25, JSON.stringify([from, held]));
    await page.mouse.up();
    assert.ok(await page.locator('.nz-side').isHidden(), 'dragging does not open the details');
    await page.locator('.nz-graph').focus();
    await page.keyboard.press('+'); await page.keyboard.press('ArrowLeft');
  });

  await step('view settings and time lapse', async () => {
    await page.locator('[data-tool="settings"]').click();
    await page.locator('.nz-side h2', { hasText: 'Ansicht einstellen' }).waitFor();
    await page.locator('[data-set="distance"]').fill('2');
    assert.equal(await page.evaluate(() => JSON.parse(localStorage.getItem('aegis-netz')).settings.distance), 2);
    await page.getByRole('button', { name: 'Standard wiederherstellen' }).click();
    assert.equal(await page.evaluate(() => JSON.parse(localStorage.getItem('aegis-netz')).settings.distance), undefined);
    await clickAway();
    await page.locator('[data-tool="play"]').click();
    await page.locator('.nz-date', { hasText: /\d{2}\.\d{2}\.2\d{3}/ }).waitFor();
    await page.waitForTimeout(3500);
    await shot('1613-knowledge-net-time-lapse');
    await page.getByRole('button', { name: 'Zeitraffer anhalten' }).click();
    await page.locator('.nz-date').waitFor({ state: 'hidden' });
  });

  await step('earlier conversations are read on request', async () => {
    await page.locator('.nz-notice', { hasText: '2 frühere Gespräche' }).getByRole('button', { name: 'Frühere Gespräche einlesen' }).or(page.locator('.nz-notice').getByRole('button', { name: 'Einlesen' })).first().click();
    await dialog().getByRole('button', { name: 'Einlesen' }).click();
    await page.locator('.nz-notice', { hasText: 'Ægis liest deine früheren Gespräche' }).waitFor();
    await context.request.post(`${BASE}/e2e/lesen`);
    await page.reload();
    await page.locator('.nz-chip').first().waitFor();
    assert.ok(await page.locator('.nz-notice').isHidden());
  });

  await step('WhatsApp chats: offered once with size and cost, then read; topics hang on person and group', async () => {
    assert.ok((await context.request.post(`${BASE}/e2e/whatsapp`)).ok());
    await page.reload();
    const offer = page.locator('.nz-notice', { hasText: '3 WhatsApp-Chats mit 12 Nachrichten' });
    await offer.getByRole('button', { name: 'Durchlesen' }).click();
    await dialog().getByText(/ungefähr 0,01\s€/).waitFor();
    await dialog().getByRole('button', { name: 'Durchlesen' }).click();
    await page.locator('.nz-notice', { hasText: 'Ægis liest deine WhatsApp-Chats: 0 von 12' }).waitFor();
    await shot('1618-knowledge-net-whatsapp-reading');
    await context.request.post(`${BASE}/e2e/lesen`);
    await page.reload();
    await page.locator('.nz-chip[data-kind="ereignis"]', { hasText: '3' }).waitFor();
    assert.ok(await page.locator('.nz-notice').isHidden());
    await rest();
    await page.goto(`${BASE}/#/netz?k=${encodeURIComponent(await idOf('Norwegenreise im Mai'))}`);
    await title('Norwegenreise im Mai');
    await page.locator('.nz-fact', { hasText: 'Die Fähre nach Bergen ist gebucht.' }).getByRole('link', { name: 'Chat mit Jonas Behrend' }).waitFor();
    await page.locator('.nz-link', { hasText: 'Bergen' }).getByText('führt nach').waitFor();
    await page.locator('.nz-link', { hasText: 'Jonas Behrend' }).waitFor();
    await rest();
    await page.waitForTimeout(900);
    await shot('1619-knowledge-net-from-whatsapp');
    await page.locator('.nz-side-head .icon-btn').click();
    await page.locator('[data-tool="settings"]').click();
    assert.ok(await page.getByRole('checkbox', { name: 'WhatsApp-Chats lesen' }).isChecked());
    await page.locator('.nz-side-head .icon-btn').click();
  });

  await step('the list shows the same without the picture', async () => {
    await page.locator('[data-view="liste"]').click();
    await page.locator('.nz-row', { hasText: 'Mara Lindholm' }).waitFor();
    await page.locator('.nz-list .nz-input').fill('hafen');
    await page.locator('.nz-row', { hasText: 'Mara Lindholm' }).waitFor({ state: 'detached' });
    assert.equal(await page.evaluate(() => document.activeElement.className), 'nz-input');
    await page.locator('.nz-list .nz-input').fill('');
    await page.emulateMedia({ colorScheme: 'light' });
    await shot('1614-knowledge-net-list');
    await page.emulateMedia({ colorScheme: 'dark' });
    await page.locator('.nz-row', { hasText: 'Lagerhalle, wird umgebaut' }).click();
    await title('Hafenstraße 12');
  });

  await step('the chat remembers: chips under the answer lead into the net', async () => {
    await page.goto(`${BASE}/#/netz?k=${encodeURIComponent(await idOf('Henrik Voss'))}`);
    await title('Henrik Voss');
    await page.getByRole('button', { name: 'Im Chat fragen' }).click();
    const line = page.locator('.nz-memory', { hasText: 'Henrik Voss' });
    await line.waitFor({ timeout: 20000 });
    await page.locator('.msg.assistant', { hasText: 'Lagerhalle' }).first().waitFor();
    await shot('1615-chat-remembered');
    await line.getByRole('link', { name: 'Henrik Voss' }).click();
    await title('Henrik Voss');
  });

  await step('a new conversation grows the net by itself', async () => {
    await page.goto(`${BASE}/#/chat?text=${encodeURIComponent('Mein Kollege Lasse Brandt wohnt in Husum.')}&senden=1`);
    await page.waitForFunction(async () => (await (await fetch('/api/netz')).json()).nodes.some((n) => n.kind === 'chat' && /Lasse Brandt/.test(n.name)));
    await page.waitForFunction(() => !document.querySelector('.main-snapshot') && document.querySelector('.msg.assistant .msg-meta'));
    const read = await (await context.request.post(`${BASE}/e2e/lesen`)).json();
    assert.ok(read.gelesen >= 1, JSON.stringify(read));
    await page.goto(`${BASE}/#/netz?k=${encodeURIComponent(await idOf('Lasse Brandt'))}`);
    await title('Lasse Brandt');
    await page.locator('.nz-link', { hasText: /^Husum/ }).getByText('wohnt in').waitFor();
  });

  await step('start page widget: a tap on a name opens it on the page', async () => {
    await page.emulateMedia({ colorScheme: 'light' });
    await page.goto(`${BASE}/#/start`);
    const canvas = page.locator('[data-widget="wissensnetz"] .nz-canvas');
    await canvas.waitFor();
    await page.locator('[data-widget="wissensnetz"] .nz-widget-foot', { hasText: 'Personen' }).waitFor();
    await page.waitForTimeout(6000);
    const box = await canvas.boundingBox();
    assert.ok(box.width > 200 && box.height > 150, JSON.stringify(box));
    await page.mouse.move(5, 5);
    await shot('1616-start-page-knowledge-net');
    // the picture is not made of elements: walk over it until the pointer says "there is something here"
    let hit = false;
    for (let y = 0.2; y < 0.9 && !hit; y += 0.04) {
      for (let x = 0.15; x < 0.9 && !hit; x += 0.03) {
        await page.mouse.move(box.x + box.width * x, box.y + box.height * y);
        hit = await canvas.evaluate((el) => el.classList.contains('over'));
        if (hit) await page.mouse.click(box.x + box.width * x, box.y + box.height * y);
      }
    }
    assert.ok(hit, 'a node under the pointer');
    await page.waitForURL(/#\/netz\?k=/);
    await page.locator('.nz-side h2').waitFor();
    await page.emulateMedia({ colorScheme: 'dark' });
  });

  await step('phone: net and details at the same time, nothing sideways; English', async () => {
    const storageState = await context.storageState();
    const phone = await (await browser.newContext({ ...devices['iPhone 15'], viewport: { width: 393, height: 852 }, colorScheme: 'dark', locale: 'de-DE', storageState })).newPage();
    watch(phone);
    await phone.goto(`${BASE}/#/netz`);
    await phone.locator('.nz-chip').first().waitFor();
    await rest(phone);
    const at = await where(await idOf('Jonas Behrend', phone), phone);
    await phone.touchscreen.tap(at.x, at.y);
    await title('Jonas Behrend', phone);
    const [side, stage] = await phone.evaluate(() => ['.nz-side', '.nz-stage'].map((s) => document.querySelector(s).getBoundingClientRect().toJSON()));
    assert.ok(side.top > stage.top + 0.35 * stage.height, 'the net stays visible above the details');
    assert.ok(await phone.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
    await phone.waitForTimeout(900);
    assert.ok((await where(await idOf('Jonas Behrend', phone), phone)).y < side.top, 'the chosen person is not hidden behind the details');
    await shot('1617-phone-knowledge-net', phone);
    const en = await (await browser.newContext({ viewport: { width: 1280, height: 860 }, locale: 'en-US', storageState })).newPage();
    watch(en);
    await en.request.put(`${BASE}/api/sprache`, { data: { sprache: 'en' } });
    await en.goto(`${BASE}/#/netz?k=${encodeURIComponent(await idOf('Jonas Behrend'))}`);
    await en.getByRole('heading', { level: 1, name: 'Knowledge net' }).waitFor();
    await en.getByText('What Ægis knows').waitFor();
    await en.locator('[data-tool="settings"]').click();
    await en.getByText('Restore defaults').waitFor();
    await en.request.put(`${BASE}/api/sprache`, { data: { sprache: 'auto' } });
  });

  assert.deepEqual(errors, []);
  console.log(`\n${passed} checks passed`);
} catch (error) {
  console.error(error);
  if (serverLog) console.error(serverLog.split('\n').slice(-25).join('\n'));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
