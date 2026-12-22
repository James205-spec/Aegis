// Oberflächentest „Skills-Seite“ (2026-12-10: umfassende Skill-Seite mit Konnektoren wie Gmail, Wallets und
// Konto mit Geldsperre, verschlüsselter Tresor, Skill-Editor, eigene Skills ganz oben, Konnektor-Symbole).
// Dienste sind nachgestellt (e2e/serve_skills.py → tests/tresor_fixtures.py).
//   node e2e/skills.mjs        (Screenshots 1000–1020)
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
const PORT = process.env.AEGIS_E2E_PORT || '8871';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-skills-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };
const FRIEND = '0x2c7536E3605D9C16a7a3D7b1898e529396a65c23';

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_skills.py')], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0', AEGIS_BACKGROUND: '0' },
});
let serverLog = '';
server.stdout.on('data', (d) => { serverLog += d; });
server.stderr.on('data', (d) => { serverLog += d; });

let passed = 0;
let failPage = null;
let failErrors = [];
const step = async (name, fn) => {
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) {
    console.error(`  ✗ ${name}`);
    if (failErrors.length) console.error('Browserfehler:', failErrors.join('\n'));
    await failPage?.screenshot({ path: join(work, 'fehler.png') }).then(() => console.error(`Bild: ${join(work, 'fehler.png')}`)).catch(() => {});
    throw error;
  }
};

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
  failPage = page; failErrors = errors;
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('console', (msg) => { if (msg.type() === 'error' && !/401|403|404|409|422|423/.test(msg.text())) errors.push(msg.text()); });
  const call = async (method, path, data) => {
    const url = path.startsWith('/e2e') ? `${BASE}${path}` : `${BASE}/api${path}`;
    const response = await context.request.fetch(url, { method, data, headers: { Origin: BASE } });
    assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
    return response.json();
  };
  const shot = async (name, opts = {}, p = page) => {
    await p.mouse.move(2, 2).catch(() => {});
    await p.waitForTimeout(450);
    await p.screenshot({ path: join(SHOTS, `${name}.png`), animations: 'disabled', ...opts });
  };
  const go = async (hash, p = page) => { await p.evaluate((x) => { location.hash = x; }, hash); await p.waitForTimeout(250); };
  let seeded;

  console.log('Ægis Skills-Seite');
  await step('Übersicht: eigene Skills ganz oben, Kennzahlen, Konnektoren mit Marken-Symbolen', async () => {
    await call('POST', '/auth/setup', ADMIN);
    await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' });
    seeded = await call('POST', '/e2e/skills');
    await page.goto(`${BASE}/#/skills`);
    await page.locator('.sk-section#eigene .sk-card.big').first().waitFor();
    const order = await page.locator('.sk-section').evaluateAll((els) => els.map((e) => e.id));
    assert.deepEqual(order.slice(0, 3), ['eigene', 'konnektoren', 'geld'], 'eigene Skills stehen oben');
    assert.equal(await page.locator('#eigene .sk-card.big').count(), 3);
    assert.ok(await page.locator('#konnektoren .sk-conn .brand-tile').count() >= 6);
    assert.ok(await page.locator('.sk-cat-tile .brand-tile svg path').count() >= 19, 'Katalog mit Marken-Symbolen');
    await shot('1000-skills-uebersicht');
    await page.locator('#konnektoren').scrollIntoViewIfNeeded();
    await page.evaluate(() => document.querySelector('#konnektoren').scrollIntoView({ block: 'start' }));
    await shot('1001-skills-konnektoren');
  });

  await step('Suche und Filter: „slack“ findet Konnektor und Skill', async () => {
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.locator('.sk-search').fill('slack');
    await page.waitForTimeout(150);
    assert.ok(await page.locator('#konnektoren .sk-conn', { hasText: 'Slack Nordlicht' }).count() === 1);
    await page.locator('.sk-search').fill('');
    await page.locator('.sk-filter .chip', { hasText: 'Geld' }).click();
    assert.equal(await page.locator('.sk-section').count(), 1);
    await page.locator('.sk-filter .chip', { hasText: 'Alle' }).click();
  });

  await step('Konnektor verbinden (Discord): Tresor fragt nach dem Passwort, Zugangsdaten kommen nie zurück', async () => {
    await page.locator('.sk-cat-tile', { hasText: 'Discord' }).click();
    await page.locator('.sk-brand-head h1', { hasText: 'Discord verbinden' }).waitFor();
    await page.locator('input[name="webhook"]').fill('https://discord.com/api/webhooks/123/geheim-webhook-token-abc');
    await shot('1002-konnektor-verbinden');
    await page.locator('.sk-actions .btn.primary', { hasText: 'Verbinden' }).click();
    await page.locator('.modal', { hasText: 'Tresor entsperren' }).waitFor();
    await page.locator('input[name="tresor-passwort"]').fill('falsch');
    await page.locator('.modal-actions .btn', { hasText: 'Entsperren' }).click();
    await page.locator('.toast', { hasText: 'stimmt nicht' }).waitFor();
    await page.locator('input[name="tresor-passwort"]').fill(ADMIN.password);
    await shot('1003-tresor-entsperren');
    await page.locator('.modal-actions .btn', { hasText: 'Entsperren' }).click();
    await page.waitForFunction(() => location.hash.startsWith('#/skills/k/'));
    await page.locator('.sk-brand-head h1', { hasText: 'Discord' }).waitFor();
    const html = await page.content();
    assert.ok(!html.includes('geheim-webhook-token'), 'Webhook-Adresse steht nirgends in der Seite');
    assert.match(await page.locator('input[name="webhook"]').getAttribute('placeholder'), /gespeichert …-abc/);
  });

  await step('Slack: Status „Verbunden“, Aktion ausprobieren', async () => {
    const data = await call('GET', '/tresor');
    const slack = data.connectors.find((c) => c.type === 'slack');
    await go(`#/skills/k/${slack.id}`);
    await page.locator('.sk-pill.ok', { hasText: 'Verbunden' }).waitFor();
    await shot('1004-konnektor-slack');
    await page.locator('.sk-action-list li', { hasText: 'Kanäle auflisten' }).locator('button').click();
    await page.locator('.modal-actions .btn', { hasText: 'Ausführen' }).click();
    await page.locator('.skill-run-out.ok', { hasText: 'allgemein' }).waitFor();
    await shot('1005-konnektor-ausprobieren', {}, page);
    await page.locator('.modal .sheet-close').click();
  });

  await step('Skill-Editor: neuer Skill mit Anleitung, Werkzeugleiste, Eingaben, Ablauf, Werkzeugen, Konnektor, Ressource', async () => {
    await go('#/skills/neu');
    await page.locator('.sk-editor input[name="name"]').fill('Reklamation bearbeiten');
    await page.locator('textarea[name="description"]').fill('Kundenreklamationen aufnehmen, prüfen und eine Antwort mit Lösung vorschlagen.');
    await page.locator('.sk-chips-edit input').fill('Kunde beschwert sich über beschädigte Ware');
    await page.locator('.sk-chips-edit input').press('Enter');
    await page.locator('.sk-colors button').nth(4).click();
    await page.locator('.sk-icon-grid button[title="heart"]').click();
    await page.locator('.sk-toolbar .sk-tb.wide', { hasText: 'Vorlage' }).click();
    await page.locator('.action-row', { hasText: 'Schritt für Schritt' }).click();
    await page.locator('textarea[name="instructions"]').press('End');
    await page.locator('#sk-eingaben .sk-add').click();
    await page.locator('#sk-eingaben .sk-row-card input').first().fill('kunde');
    await page.locator('#sk-eingaben .sk-row-card input').nth(1).fill('Kunde');
    await page.locator('#sk-eingaben .sk-row-card .switch').click();
    await page.locator('#sk-eingaben .sk-add').click();
    await page.locator('#sk-eingaben .sk-row-card').nth(1).locator('input').first().fill('auftrag');
    await page.locator('#sk-eingaben .sk-row-card').nth(1).locator('input').nth(1).fill('Auftragsnummer');
    for (const t of ['Reklamation aufnehmen', 'Auftrag im Firmenwissen prüfen', 'Lösung vorschlagen']) {
      await page.locator('#sk-ablauf .sk-add').click();
      await page.locator('#sk-ablauf .sk-step-title').last().fill(t);
    }
    await page.locator('.sk-tool-chip', { hasText: 'Wissen durchsuchen' }).first().click().catch(() => {});
    await page.locator('#sk-verbindungen .sk-pick', { hasText: 'Slack Nordlicht' }).click();
    await page.locator('#sk-ressourcen .sk-res-add', { hasText: 'Text anlegen' }).click();
    await page.locator('.modal input').first().fill('Kulanzregeln');
    await page.locator('.modal textarea').fill('Bis 50 € ohne Rückfrage erstatten. Darüber: Teamleitung.');
    await page.locator('.modal-actions .btn', { hasText: 'Übernehmen' }).click();
    await page.evaluate(() => window.scrollTo(0, 0));
    assert.ok(await page.locator('.sk-dirty:not([hidden])').count() === 1, 'zeigt „Nicht gespeichert“');
    await shot('1006-editor-neu');
    await page.locator('#sk-eingaben').evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await page.evaluate(() => window.scrollBy(0, -70));
    await shot('1007-editor-eingaben-ablauf');
    await page.locator('#sk-verbindungen').evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await page.evaluate(() => window.scrollBy(0, -70));
    await shot('1008-editor-konnektoren-ressourcen');
    await page.keyboard.press('Control+s');
    await page.waitForFunction(() => /#\/skills\/s\/\d+/.test(location.hash));
    const skills = await call('GET', '/skills');
    const made = skills.find((s) => s.name === 'Reklamation bearbeiten');
    assert.equal(made.extra.inputs.length, 2);
    assert.equal(made.extra.steps.length, 3);
    assert.equal(made.extra.resources[0].name, 'Kulanzregeln');
    assert.equal(made.extra.connectors.length, 1);
    assert.match(made.instructions, /## Ziel/);
  });

  await step('Großer Skill: Anleitung mit Live-Vorschau, Vorschau „So sieht Ægis ihn“', async () => {
    const skills = await call('GET', '/skills');
    const big = skills.find((s) => s.name === 'Angebot prüfen');
    await go(`#/skills/s/${big.id}`);
    await page.locator('.sk-md-preview table').waitFor();
    await page.evaluate(() => document.querySelectorAll('.toast').forEach((t) => t.remove()));
    await page.locator('#sk-anleitung').evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await page.evaluate(() => window.scrollBy(0, -70));
    await shot('1009-editor-anleitung-vorschau');
    await page.locator('#sk-vorschau').evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await page.evaluate(() => window.scrollBy(0, -70));
    await shot('1010-editor-so-sieht-aegis-ihn');
  });

  await step('Geld: Wallets als Karten, Notaus, gesperrte Testwallet', async () => {
    await go('#/skills/geld');
    await page.locator('.sk-wallet.locked').waitFor();
    await shot('1011-geld-uebersicht');
  });

  await step('Wallet: Guthaben, Geldsperre mit Grenzen, Verlauf', async () => {
    await go(`#/skills/wallet/${seeded.wallet}`);
    await page.locator('.sk-balance-total').waitFor();
    assert.match(await page.locator('.sk-balance-total').innerText(), /265,46/);
    await shot('1012-wallet-geldsperre');
    await go(`#/skills/wallet/${seeded.test}`);
    await page.locator('.btn', { hasText: 'Geldsperre aufheben' }).waitFor();
    await shot('1013-wallet-gesperrt');
  });

  await step('Tresor: alle Zugangsdaten, nur Felder und Hinweise', async () => {
    await go('#/skills/tresor');
    await page.locator('.sk-vault-list li').first().waitFor();
    const text = await page.locator('.page').innerText();
    assert.ok(!text.includes('xoxb-test') && !text.includes('4c0883a6'));
    await shot('1014-tresor');
  });

  await step('Chat: Ægis zahlt nach Rückfrage, die Geldsperre zählt mit', async () => {
    await go('#/chat');
    await page.getByLabel('Nachricht').fill(`Zahl 12 USDC an ${FRIEND} für Domain nordlicht.example`);
    await page.getByLabel('Nachricht').press('Enter');
    let answer = page.locator('.msg.assistant').last();
    await answer.locator('.msg-meta').waitFor({ timeout: 30000 });
    assert.match(await answer.innerText(), /Rückfrage/);
    await page.getByLabel('Nachricht').fill('ja');
    await page.getByLabel('Nachricht').press('Enter');
    await page.waitForFunction(() => document.querySelectorAll('.msg.assistant').length >= 2);
    answer = page.locator('.msg.assistant').last();
    await answer.locator('.msg-meta').waitFor({ timeout: 30000 });
    assert.match(await answer.innerText(), /Erledigt: 12 USDC/);
    await shot('1015-chat-zahlung');
  });

  await step('Chat: Kalender über den Konnektor', async () => {
    await go('#/chat');
    await page.locator('.new-chat, [aria-label="Neuer Chat"]').first().click().catch(() => {});
    await page.getByLabel('Nachricht').fill('Was steht diese Woche im Kalender?');
    await page.getByLabel('Nachricht').press('Enter');
    const answer = page.locator('.msg.assistant').last();
    await answer.locator('.msg-meta').waitFor({ timeout: 30000 });
    assert.match(await answer.innerText(), /Abstimmung Polarstern/);
    await shot('1016-chat-kalender');
  });

  await step('Hell: Übersicht', async () => {
    const light = await browser.newContext({ viewport: { width: 1480, height: 1000 }, deviceScaleFactor: 2, colorScheme: 'light', locale: 'de-DE', storageState: await context.storageState() });
    const p = await light.newPage();
    p.on('pageerror', (error) => errors.push(error.message));
    await p.goto(`${BASE}/#/skills`);
    await p.locator('#eigene .sk-card.big').first().waitFor();
    await p.evaluate(() => document.documentElement.setAttribute('data-theme', 'light'));
    await shot('1017-skills-hell', {}, p);
    await light.close();
  });

  await step('Handy: Übersicht, Editor, Wallet', async () => {
    const ctx = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE', storageState: await context.storageState() });
    const p = await ctx.newPage();
    p.on('pageerror', (error) => errors.push(error.message));
    await p.goto(`${BASE}/#/skills`);
    await p.locator('#eigene .sk-card.big').first().waitFor();
    await shot('1018-handy-skills', {}, p);
    const skills = await call('GET', '/skills');
    await go(`#/skills/s/${skills.find((s) => s.name === 'Angebot prüfen').id}`, p);
    await p.locator('.sk-editor-nav').waitFor();
    await shot('1019-handy-editor', {}, p);
    await go(`#/skills/wallet/${seeded.wallet}`, p);
    await p.locator('.sk-balance-total').waitFor();
    await shot('1020-handy-wallet', {}, p);
    await ctx.close();
  });

  await step('Handy: keine Seite lässt sich seitlich verschieben (Wischen quer bleibt stehen)', async () => {
    const ctx = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE', storageState: await context.storageState() });
    const p = await ctx.newPage();
    const cdp = await ctx.newCDPSession(p);
    const touch = async (type, x, y) => cdp.send('Input.dispatchTouchEvent', { type, touchPoints: type === 'touchEnd' ? [] : [{ x, y }] });
    const skills = await call('GET', '/skills');
    const pages = ['#/skills', `#/skills/s/${skills.find((s) => s.name === 'Angebot prüfen').id}`, '#/skills/neu', '#/skills/geld',
      `#/skills/wallet/${seeded.wallet}`, '#/skills/tresor', '#/skills/konnektor/slack'];
    await p.goto(`${BASE}/#/skills`);
    await p.locator('#eigene .sk-card.big').first().waitFor();
    for (const hash of pages) {
      await go(hash, p);
      await p.waitForTimeout(700);
      const wide = await p.evaluate(() => { const m = document.querySelector('main'); return { sw: m.scrollWidth, cw: m.clientWidth, doc: document.documentElement.scrollWidth, vw: innerWidth }; });
      assert.ok(wide.sw <= wide.cw + 1 && wide.doc <= wide.vw + 1, `${hash} ist breiter als der Bildschirm: ${JSON.stringify(wide)}`);
      // quer über die Seite wischen (unterhalb der Kopfzeile, nicht auf einer Filterleiste)
      await touch('touchStart', 300, 560);
      for (let x = 280; x >= 60; x -= 40) await touch('touchMove', x, 562);
      await touch('touchEnd', 60, 562);
      await p.waitForTimeout(250);
      const moved = await p.evaluate(() => ({ main: document.querySelector('main').scrollLeft, doc: document.scrollingElement.scrollLeft, x: window.scrollX }));
      assert.deepEqual(moved, { main: 0, doc: 0, x: 0 }, `${hash} hat sich seitlich bewegt`);
    }
    await ctx.close();
  });

  assert.deepEqual(errors, [], `Fehler im Browser: ${errors.join(' | ')}`);
  console.log(`\n${passed} Schritte bestanden.`);
} catch (error) {
  console.error(error);
  console.error(serverLog.slice(-4000));
  process.exitCode = 1;
} finally {
  await browser?.close();
  server.kill();
}
