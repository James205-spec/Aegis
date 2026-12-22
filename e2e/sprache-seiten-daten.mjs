// UI test "English pages with data" (nightly list L3b onwards): pages that need content – knowledge databases, case
// files and, part by part, the other pages of L3 – are opened in English on a server seeded with an AI team, case
// files, knowledge databases, radar reports and tasks (e2e/serve_startseite.py). The seeded content itself stays German;
// the check is that no German text of the page's own catalog section shows up.
// Run:  node e2e/sprache-seiten-daten.mjs        (screenshots to docs/screenshots/1194-…)
import { execFileSync, spawn } from 'node:child_process';
import { mkdtempSync, mkdirSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import assert from 'node:assert/strict';

const require = createRequire(import.meta.url);
const { chromium, devices } = require('playwright');

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const PYTHON = process.env.AEGIS_PYTHON || join(ROOT, '.venv/bin/python');
const PORT = process.env.AEGIS_E2E_PORT || '8966';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-lang-data-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Alex Morgan', email: 'alex@northwind.example', password: 'Northwind-Admin-2026' };

// German catalog texts of the given sections (long enough to be unambiguous, without placeholders)
const DE = JSON.parse(readFileSync(join(ROOT, 'aegis/web/i18n/de.json'), 'utf8'));
const EN = JSON.parse(readFileSync(join(ROOT, 'aegis/web/i18n/en.json'), 'utf8'));
const germanOf = (...prefixes) => Object.entries(DE)
  .filter(([key, text]) => prefixes.some((p) => key.startsWith(`${p}.`)) && text.length >= 10 && !text.includes('{') && text !== EN[key])
  .map(([, text]) => text.trim());
const assertNoGerman = (text, prefixes, serverTexts = []) => {
  // Only whole lines count: a catalog text may also be part of German content the server sends (L4)
  const lines = new Set(text.split('\n').map((line) => line.trim()));
  const found = germanOf(...prefixes).filter((german) => lines.has(german) && !serverTexts.includes(german));
  assert.deepEqual(found, [], `German texts on an English page: ${found.join(' | ')}`);
};

let passed = 0;
const step = async (name, fn) => {
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) { console.error(`  ✗ ${name}`); throw error; }
};

// Mail sources on a pretend Mac (Apple Mail plus an inbox folder) and a WhatsApp export for the mail and WhatsApp pages
const HOME = join(work, 'home');
execFileSync(PYTHON, ['-c', `import sys
from pathlib import Path
from tests import mail_fixtures as mf, wellbeing_fixtures as wf
home = Path(sys.argv[1])
mf.build_apple(home)
mf.build_inbox(home / 'Documents' / '\u00c6gis' / 'E-Mail-Eingang')
name, data = wf.export()
(home / 'chat.txt').write_bytes(data)`, HOME], { cwd: ROOT });

let log = '';
const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_startseite.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, HOME, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0', AEGIS_BACKGROUND: '0' },
});
server.stdout.on('data', (d) => { log += d; });
server.stderr.on('data', (d) => { log += d; });

let browser;
try {
  for (let i = 0; i < 150; i += 1) {
    try { if ((await fetch(`${BASE}/api/health`)).ok) break; } catch { /* not ready yet */ }
    await new Promise((r) => setTimeout(r, 150));
  }
  browser = await chromium.launch();
  const context = await browser.newContext({ viewport: { width: 1480, height: 1000 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'en-GB' });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  const call = async (method, path, data) => {
    const url = path.startsWith('/e2e') ? `${BASE}${path}` : `${BASE}/api${path}`;
    const response = await context.request.fetch(url, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };
  const shot = async (target, name) => {
    await target.mouse.move(5, 5);
    await target.evaluate(() => document.querySelectorAll('#toasts .toast').forEach((n) => n.remove()));
    await target.waitForTimeout(500);
    await target.screenshot({ path: join(SHOTS, `${name}.png`) });
  };
  const main = page.locator('main');
  const heading = async (text) => {
    await page.locator('.page-head h1').first().waitFor({ timeout: 15000 });
    assert.equal((await page.locator('.page-head h1').first().innerText()).trim(), text);
  };

  await step('Account in English with an AI team, case files and knowledge databases', async () => {
    await call('POST', '/auth/setup', ADMIN);
    await call('PUT', '/settings', { company_name: 'Northwind Ltd', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384', osint_enabled: '1', radar_enabled: '1' });
    await call('POST', '/e2e/startseite');
    await call('PUT', '/sprache', { sprache: 'en' });
  });

  await step('Knowledge: overview with databases, documents and settings in English', async () => {
    await page.goto(`${BASE}/#/wissen`);
    await heading('Knowledge');
    await page.locator('.kb-card').first().waitFor();
    await page.waitForTimeout(500);
    const text = await main.innerText();
    assert.match(text, /New knowledge database/i);
    assertNoGerman(text, ['knowledge']);
    await shot(page, '1194-wissen-englisch');
    await page.locator('.kb-card').first().click();
    await page.locator('.page-head h1').first().waitFor();
    await page.waitForTimeout(800);
    const detail = await main.innerText();
    assert.match(detail, /Search|Documents/);
    assertNoGerman(detail, ['knowledge']);
    await shot(page, '1195-wissensdatenbank-englisch');
  });

  await step('Case files: list, filters and a case file in English', async () => {
    await page.goto(`${BASE}/#/akten`);
    await page.locator('.akte-card').first().waitFor({ timeout: 15000 });
    await page.waitForTimeout(500);
    const text = await main.innerText();
    assert.match(text, /\d+ case files?/i); assert.equal((await page.locator('.page-head h1').first().innerText()).trim(), 'Case files');
    assertNoGerman(text, ['files', 'teamparts']);
    await shot(page, '1196-akten-englisch');
    await page.locator('.akte-card').first().click();
    await page.locator('.akte-hero').waitFor();
    await page.waitForTimeout(500);
    const detail = await main.innerText();
    assertNoGerman(detail, ['files', 'teamparts']);
    assert.match(detail, /Ask Vera|PDF/);
    await shot(page, '1197-akte-englisch');
  });

  await step('Case files on the phone in English', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 13'], colorScheme: 'dark', locale: 'en-GB' });
    const phonePage = await phone.newPage();
    phonePage.on('pageerror', (error) => errors.push(error.message));
    await phone.request.post(`${BASE}/api/auth/login`, { data: { email: ADMIN.email, password: ADMIN.password }, headers: { Origin: BASE } });
    await phonePage.goto(`${BASE}/#/akten`);
    await phonePage.locator('.akte-card').first().waitFor({ timeout: 15000 });
    assertNoGerman(await phonePage.locator('main').innerText(), ['files', 'teamparts']);
    await phone.close();
  });

  await step('Skills & tools: own skills, connectors, money and tools in English', async () => {
    await page.goto(`${BASE}/#/skills`);
    await heading('Skills');
    await page.locator('.sk-section').first().waitFor();
    await page.waitForTimeout(500);
    const text = await main.innerText();
    assert.match(text, /\d+ active/);
    assertNoGerman(text, ['skills', 'tool', 'toolcat']);
    await shot(page, '1198-skills-englisch');
  });

  await step('Skill editor: sections, inputs, tools and templates in English', async () => {
    await page.goto(`${BASE}/#/skills/neu`);
    await page.locator('.page-head h1').first().waitFor({ timeout: 15000 });
    await page.waitForTimeout(600);
    const text = await main.innerText();
    assertNoGerman(text, ['skilled', 'tool', 'toolcat']);
    await shot(page, '1199-skill-editor-englisch');
  });

  await step('Vault and money: locked vault and wallets in English', async () => {
    await page.goto(`${BASE}/#/skills/tresor`);
    await page.locator('.page-head h1').first().waitFor({ timeout: 15000 });
    await page.waitForTimeout(500);
    assertNoGerman(await main.innerText(), ['vault']);
    await shot(page, '1400-tresor-englisch');
    await page.goto(`${BASE}/#/skills/geld`);
    await page.locator('.page-head h1').first().waitFor({ timeout: 15000 });
    await page.waitForTimeout(500);
    assertNoGerman(await main.innerText(), ['vault', 'skills']);
  });

  await step('Terminal: lock screen, shell bar and quick commands in English', async () => {
    await page.goto(`${BASE}/#/start`);
    await page.locator('.sg-bar .term-launch').click();
    await page.locator('.term-lock').waitFor();
    assertNoGerman(await page.locator('.term-window').innerText(), ['terminal']);
    await page.locator('.term-lock-input').fill('wrong password');
    await page.locator('.term-lock button[type="submit"]').click();
    await page.locator('.term-lock-error').waitFor();
    assertNoGerman(await page.locator('.term-window').innerText(), ['terminal']);
    await page.locator('.term-lock-input').fill(ADMIN.password);
    await page.locator('.term-lock button[type="submit"]').click();
    await page.locator('.term-lock').waitFor({ state: 'detached' });
    await page.waitForTimeout(1500);
    const chips = (await page.locator('.term-chip').allInnerTexts()).map((s) => s.replace('❯', '').trim());
    assert.ok(chips.includes('run help'), chips.join(' | '));
    assertNoGerman(await page.locator('.term-window').innerText(), ['terminal']);
    await shot(page, '1401-terminal-englisch');
    await page.locator('.term-ctl.close').click();
    await page.locator('.term-window').waitFor({ state: 'hidden' });
  });

  await step('AI team: members, tasks, watches and a member page in English', async () => {
    await page.goto(`${BASE}/#/team`);
    await page.locator('.team-card').first().waitFor({ timeout: 15000 });
    await page.waitForTimeout(600);
    let text = await main.innerText();
    assert.match(text, /working|ready|waiting/);
    assertNoGerman(text, ['team', 'teamparts', 'teamplus']);
    await shot(page, '1402-team-englisch');
    await page.locator('.team-card', { hasText: 'Vera' }).first().click();
    await page.waitForTimeout(1200);
    text = await main.innerText();
    assertNoGerman(text, ['team', 'teamparts', 'teamplus', 'tool', 'toolcat']);
    await shot(page, '1403-team-mitglied-englisch');
  });

  await step('New AI team member: templates, look, tools and connectors in English', async () => {
    await page.goto(`${BASE}/#/team/neu`);
    await page.locator('.page-head h1').first().waitFor({ timeout: 15000 });
    await page.waitForTimeout(800);
    const text = await main.innerText();
    assertNoGerman(text, ['team', 'teamparts', 'teamplus', 'tool', 'toolcat']);
    await shot(page, '1404-team-neu-englisch');
  });

  await step('Projects: list and empty state in English', async () => {
    await page.goto(`${BASE}/#/projekte`);
    await page.locator('.page-head h1').first().waitFor({ timeout: 15000 });
    await page.waitForTimeout(600);
    assertNoGerman(await main.innerText(), ['projects', 'teamparts']);
    await shot(page, '1405-projekte-englisch');
  });

  const mailsIdle = async () => {
    for (let i = 0; i < 150; i += 1) {
      const data = await call('GET', '/mails/overview');
      if (!data.running) return data;
      await page.waitForTimeout(200);
    }
    throw new Error('Mail fetch does not finish');
  };

  await step('Email: sources, overview and invoices in English', async () => {
    await page.goto(`${BASE}/#/mails/quellen`);
    await heading('Where do the mails come from?');
    await page.locator('.mail-found-row button').first().waitFor({ timeout: 15000 });
    const setUp = page.locator('.mail-found-row button:not([disabled])');
    for (let i = 0; i < 4 && await setUp.count(); i += 1) {
      await setUp.first().click();
      await page.waitForTimeout(600);
      await mailsIdle();
      await page.waitForTimeout(600);
    }
    const data = await mailsIdle();
    assert.ok(data.stats.mails > 0, 'no mails were read');
    assert.ok(!/Einrichten/.test(await main.innerText()));
    assertNoGerman(await main.innerText(), ['mails']);
    await page.goto(`${BASE}/#/mails`);
    await page.locator('.kpi-value').first().waitFor({ timeout: 15000 });
    await page.waitForTimeout(600);
    const text = await main.innerText();
    assert.match(text, /Open invoices/i);
    assertNoGerman(text, ['mails']);
    await shot(page, '1406-mails-englisch');
    await page.goto(`${BASE}/#/mails/rechnungen`);
    await page.waitForTimeout(900);
    assertNoGerman(await main.innerText(), ['mails']);
    await shot(page, '1407-rechnungen-englisch');
  });

  await step('Email: new draft form in English', async () => {
    await page.goto(`${BASE}/#/mails/neu`);
    await page.locator('.page-head h1').first().waitFor({ timeout: 15000 });
    await page.waitForTimeout(800);
    const text = await main.innerText();
    assertNoGerman(text, ['maildraft', 'mails']);
    assert.ok(!/beispiel\.de/.test(await page.content()));
    await shot(page, '1408-mail-entwurf-englisch');
  });

  // Charts on the WhatsApp pages are drawn by the server and stay German until L4 (server texts in the user's language).
  const textWithoutCharts = () => page.evaluate(() => {
    const copy = document.querySelector('main').cloneNode(true);
    copy.querySelectorAll('.wa-chart').forEach((n) => n.remove());
    document.body.append(copy);
    const text = copy.innerText;
    copy.remove();
    return text;
  });

  await step('WhatsApp: imported chat, contact page and automatic sync in English', async () => {
    const response = await context.request.post(`${BASE}/api/whatsapp/import`, { headers: { Origin: BASE }, multipart: { file: { name: 'WhatsApp Chat with Timo.txt', mimeType: 'text/plain', buffer: readFileSync(join(HOME, 'chat.txt')) } } });
    assert.ok(response.ok(), await response.text());
    const preview = await response.json();
    await call('POST', `/whatsapp/import/${preview.token}`, { me_name: 'Robin', relation: 'freunde' });
    await page.goto(`${BASE}/#/whatsapp`);
    await heading('Am I keeping in touch enough?');
    await page.waitForTimeout(900);
    assertNoGerman(await textWithoutCharts(), ['wa']);
    await shot(page, '1409-whatsapp-englisch');
    await page.goto(`${BASE}/#/whatsapp/kontakte`);
    await page.waitForTimeout(900);
    const contact = page.locator('a[href^="#/whatsapp/kontakt/"]').first();
    await contact.waitFor({ timeout: 15000 });
    await contact.click();
    await page.waitForTimeout(1200);
    const contactText = await textWithoutCharts();
    assert.match(contactText, /Responsiveness|Detail/);
    assertNoGerman(contactText, ['wa']);
    await shot(page, '1410-whatsapp-kontakt-englisch');
    await page.goto(`${BASE}/#/whatsapp/auto`);
    await page.waitForTimeout(1200);
    assertNoGerman(await main.innerText(), ['waauto', 'wa']);
    await shot(page, '1411-whatsapp-auto-englisch');
  });

  await step('Wellbeing: consent page in English', async () => {
    await page.goto(`${BASE}/#/whatsapp/befinden`);
    await page.locator('.page-head h1').first().waitFor({ timeout: 15000 });
    await page.waitForTimeout(900);
    assertNoGerman(await main.innerText(), ['wellbeing']);
    await shot(page, '1412-befinden-englisch');
  });

  await step('Research: check kinds, a company check and deep research in English', async () => {
    await page.goto(`${BASE}/#/recherche`);
    await page.locator('.page-head h1').first().waitFor({ timeout: 15000 });
    await page.getByRole('tab', { name: 'Company check' }).waitFor({ timeout: 15000 });
    assertNoGerman(await main.innerText(), ['osint', 'osintkind']);
    await shot(page, '1413-recherche-englisch');
    const created = await call('POST', '/osint/cases?wait=1', { kind: 'company', target: 'Aurum Rohstoffhandel GmbH', purpose: 'lieferantenpruefung', options: { domain: 'aurum.example' } });
    await page.goto(`${BASE}/#/recherche/${created.id}`);
    await page.locator('.case-head h1').first().waitFor({ timeout: 30000 });
    await page.waitForTimeout(1500);
    const text = await main.innerText();
    assert.match(text, /Company check/);
    // The consistency table's row names come from the server (osint/consistency.py) and stay German until L4
    assertNoGerman(text, ['osint', 'osintkind', 'osintperson'], ['Firmenname']);
    await shot(page, '1414-firmenpruefung-englisch');
    await page.goto(`${BASE}/#/recherche/tief`);
    await page.waitForTimeout(1200);
    assertNoGerman(await main.innerText(), ['osint', 'osintdeep', 'osintkind']);
  });

  await step('Traffic cameras and AI radar in English', async () => {
    await page.goto(`${BASE}/#/verkehrskameras`);
    await page.locator('.page-head h1').first().waitFor({ timeout: 15000 });
    await page.waitForTimeout(900);
    assertNoGerman(await main.innerText(), ['cams']);
    await shot(page, '1415-verkehrskameras-englisch');
    await page.goto(`${BASE}/#/radar/quellen`);
    await page.locator('.radar-source').first().waitFor({ timeout: 15000 });
    await page.waitForTimeout(600);
    const sources = await main.innerText();
    assert.match(sources, /Blogs and feeds/);
    assertNoGerman(sources, ['radar', 'radarkind', 'radarsrc']);
    await shot(page, '1416-radar-quellen-englisch');
    await page.goto(`${BASE}/#/radar/berichte`);
    await page.waitForTimeout(900);
    const reports = await main.innerText();
    assert.ok(!/ Uhr\b/.test(reports), 'next report time in English');
    assertNoGerman(reports, ['radar']);
    await shot(page, '1417-radar-berichte-englisch');
  });

  await step('Local AI: models, hardware check and model folder in English', async () => {
    await page.goto(`${BASE}/#/lokal`);
    await page.locator('.page-head h1').first().waitFor({ timeout: 15000 });
    await page.waitForTimeout(1200);
    // Model descriptions come from the server's model catalog and stay German until L4
    assertNoGerman(await main.innerText(), ['lokal']);
    await shot(page, '1418-lokale-ki-englisch');
    await page.goto(`${BASE}/#/lokal/hardware`);
    await page.locator('.page-head h1').first().waitFor({ timeout: 15000 });
    await page.waitForTimeout(900);
    assertNoGerman(await main.innerText(), ['lokalhw', 'lokal']);
    await shot(page, '1419-hardware-check-englisch');
    await page.goto(`${BASE}/#/lokal/ordner`);
    await page.locator('.page-head h1').first().waitFor({ timeout: 15000 });
    await page.waitForTimeout(900);
    assertNoGerman(await main.innerText(), ['lokalordner']);
  });

  await step('Trading: overview, limits and whale radar in English', async () => {
    await page.goto(`${BASE}/#/trading`);
    await page.locator('.page-head h1').first().waitFor({ timeout: 15000 });
    await page.waitForTimeout(1500);
    const text = await main.innerText();
    assert.ok(!/\d von \d/.test(text), 'limits read "x of y"');
    assertNoGerman(text, ['trading']);
    await shot(page, '1420-trading-englisch');
    await page.goto(`${BASE}/#/trading/wale`);
    await page.waitForTimeout(1200);
    assertNoGerman(await main.innerText(), ['trading']);
    await page.goto(`${BASE}/#/trading/einstellungen`);
    await page.waitForTimeout(1200);
    assertNoGerman(await main.innerText(), ['trading']);
    await shot(page, '1421-trading-einstellungen-englisch');
  });

  await step('Server messages: the app asks for English and error messages come back in English', async () => {
    const request = page.waitForRequest((r) => r.url().includes('/api/') && r.method() === 'GET');
    await page.goto(`${BASE}/#/start`);
    assert.equal((await request).headers()['x-aegis-lang'], 'en');
    const message = await page.evaluate(async () => {
      const { get } = await import('/static/js/api.js');
      try { await get('/conversations/does-not-exist'); return ''; } catch (error) { return error.message; }
    });
    assert.equal(message, 'Conversation not found.');
  });

  assert.deepEqual(errors, [], errors.join('\n'));
  console.log(`${passed} flows passed.`);
} catch (error) {
  console.error(error);
  console.error('--- Server ---\n', log.slice(-4000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
  rmSync(work, { recursive: true, force: true });
}
