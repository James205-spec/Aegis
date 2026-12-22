// Oberflächentest „E-Mails überblicken und vorformulieren“: Posteingang mit Ansichten, Postfächern und Lesebereich,
// Antworten von der KI vorformulieren lassen – im API-Modus (Mistral) und im Lokal-Modus (Qwen 3 auf dem Mac) –,
// freigeben und im Mailprogramm öffnen, neue Mail, Entwürfe-Liste, Entwurf im Chat und auf dem iPhone.
// Aufruf:  node e2e/mails-entwurf.mjs        (Screenshots nach docs/screenshots/700-…709-…)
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
const PORT = process.env.AEGIS_E2E_PORT || '8813';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-mails-entwurf-'));
const HOME = join(work, 'home');
const DROP = join(HOME, 'Documents', 'Ægis');
mkdirSync(SHOTS, { recursive: true });
mkdirSync(DROP, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

let passed = 0;
let current = null;  // Seite für das Fehlerfoto
const step = async (name, fn) => {
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) {
    console.error(`  ✗ ${name}`);
    if (process.env.AEGIS_E2E_FAILSHOT) await current?.screenshot({ path: process.env.AEGIS_E2E_FAILSHOT }).catch(() => {});
    throw error;
  }
};

execFileSync(PYTHON, ['-c', `import sys
from pathlib import Path
from tests import mail_fixtures as mf
home = Path(sys.argv[1])
mf.build_apple(home)
mf.build_thunderbird(home)
inbox = mf.build_inbox(home / 'Documents' / 'Ægis' / 'E-Mail-Eingang')
(inbox / 'runde.eml').write_bytes(mf.rundmail())`, HOME], { cwd: ROOT, env: { ...process.env, HOME } });

let log = '';
const server = spawn(PYTHON, ['e2e/serve_mails.py'], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, HOME, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0', AEGIS_DROP_DIR: DROP },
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
  const context = await browser.newContext({ viewport: { width: 1600, height: 1000 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
  const page = await context.newPage();
  current = page;
  const errors = [];
  if (process.env.AEGIS_E2E_DEBUG) {
    page.on('response', async (r) => { if (r.request().method() !== 'GET') console.log('   ', r.request().method(), r.url().replace(BASE, ''), r.status(), r.status() >= 400 ? await r.text() : ''); });
    page.on('console', (m) => console.log('    console:', m.text()));
  }
  page.on('pageerror', (error) => errors.push(error.message));
  const api = context.request;
  const shot = async (name) => {
    await page.mouse.move(5, 5);
    await page.waitForTimeout(500);
    await page.screenshot({ path: join(SHOTS, `${name}.png`) });
  };
  const idle = async () => {
    for (let i = 0; i < 100; i += 1) {
      const data = await (await api.get(`${BASE}/api/mails/overview`)).json();
      if (!data.running) return data;
      await page.waitForTimeout(200);
    }
    throw new Error('Abruf wird nicht fertig');
  };

  await step('Konto, Mistral-Schlüssel und drei Quellen', async () => {
    assert.equal((await api.post(`${BASE}/api/auth/setup`, { data: ADMIN })).status(), 200);
    await api.put(`${BASE}/api/settings`, { data: { company_name: 'Nordlicht GmbH', llm_provider: 'mistral', mistral_api_key: 'test-key', mail_ai_enabled: false, embed_provider: 'lokal', embed_model: 'hash-384' } });
    await api.put(`${BASE}/api/mails/einstellungen`, { data: { unterschrift: 'Robin Falk\nNordlicht GmbH · Kiel', ton: '' } });
    for (const kind of ['apple', 'thunderbird', 'ordner']) {
      const src = await (await api.post(`${BASE}/api/mails/quellen`, { data: { kind, path: '' } })).json();
      await api.post(`${BASE}/api/mails/quellen/${src.id}/abrufen?warten=true`);
      await idle();
    }
    const stats = (await (await api.get(`${BASE}/api/mails/overview`)).json()).stats;
    assert.equal(stats.mails, 8);
  });

  await step('Posteingang: Ansichten, Postfächer, Liste und Lesebereich', async () => {
    await page.goto(`${BASE}/#/mails/posteingang`);
    await page.locator('.mi-row').first().waitFor();
    assert.equal(await page.locator('.mi-row').count(), 8);
    await page.locator('.mi-reader .mi-title').waitFor();
    await page.locator('.mi-view', { hasText: 'Ungelesen' }).waitFor();
    await page.locator('.mi-group', { hasText: 'Heute' }).waitFor();
    await page.locator('.mi-row', { hasText: 'Rückfrage zum Vertrag' }).click();
    await page.locator('.mi-reader .mi-title', { hasText: 'Rückfrage zum Vertrag' }).waitFor();
    await page.locator('.md-model-pill', { hasText: 'API · Mistral AI' }).waitFor();
    await shot('700-inbox-overview');
  });

  await step('Filtern: Rechnungen, ein Postfach, Suche', async () => {
    await page.locator('.mi-view', { hasText: 'Rechnungen' }).click();
    await page.waitForFunction(() => document.querySelectorAll('.mi-row').length === 4);
    await page.locator('.mi-view', { hasText: 'robin@nordlicht.example' }).click();
    await page.waitForFunction(() => document.querySelectorAll('.mi-row').length === 3);
    await page.locator('.mi-view', { hasText: 'Alle Mails' }).click();
    await page.getByRole('searchbox', { name: 'Mails durchsuchen' }).fill('Abnahme');
    await page.waitForFunction(() => document.querySelectorAll('.mi-row').length === 1);
    await page.locator('.mi-reader .mi-title', { hasText: 'Termin Abnahme' }).waitFor();
    await shot('701-posteingang-suche-allen-antworten');
  });

  await step('Antwort an alle vorformulieren (API-Modus)', async () => {
    const quick = page.locator('.mi-reader .md-quick');
    await quick.getByRole('tab', { name: 'Allen antworten' }).click();
    await quick.getByRole('textbox', { name: 'Anweisung für die Antwort' }).fill('der 3.12. passt mir');
    await quick.getByRole('button', { name: 'Entwurf schreiben' }).click();
    const composer = page.locator('.mi-reader .md-composer');
    await composer.waitFor();
    assert.equal(await composer.getByRole('textbox', { name: 'An', exact: true }).inputValue(), 'Projektteam <team@kunde.example>');
    assert.match(await composer.getByRole('textbox', { name: 'Cc', exact: true }).inputValue(), /Lea Sommer .*Projektbüro/);
    assert.match(await composer.getByRole('textbox', { name: 'Text', exact: true }).inputValue(), /der 3\.12\. passt mir[\s\S]*Viele Grüße\nRobin Falk\nNordlicht GmbH/);
    await composer.getByText(/API · .*ministral-14b-2512/).waitFor();
    await page.getByRole('searchbox', { name: 'Mails durchsuchen' }).fill('');
    await page.waitForTimeout(400);
    await page.locator('.mi-row', { hasText: 'Termin Abnahme' }).click();
    await page.locator('.mi-reader .mi-draft-link').click();
    await page.locator('.mi-reader .md-composer').waitFor();
    await page.locator('.mi-reader .md-composer').evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await shot('702-draft-api-reply-to-all');
  });

  await step('Lokal-Modus: das lokale Modell schreibt die Antwort', async () => {
    await page.locator('.mi-row', { hasText: 'Präsentation für Montag' }).click();
    const quick = page.locator('.mi-reader .md-quick');
    await quick.locator('.mode-switch button', { hasText: 'Lokal' }).click();
    await page.locator('.toast', { hasText: 'Lokal-Modus' }).waitFor();
    await quick.locator('.md-model-pill.is-lokal').waitFor();
    await quick.getByRole('combobox', { name: 'Ton' }).selectOption('kurz');
    await quick.getByRole('button', { name: 'Entwurf schreiben' }).click();
    const composer = page.locator('.mi-reader .md-composer');
    await composer.waitFor();
    await composer.getByText('Lokal · Qwen 3 8B').waitFor();
    assert.match(await composer.getByRole('textbox', { name: 'Text', exact: true }).inputValue(), /^Hallo Lea,\n\nklar, die Präsentation/);
    await composer.locator('.md-variants button').nth(1).click();
    assert.match(await composer.getByRole('textbox', { name: 'Text', exact: true }).inputValue(), /Zwischenstand/);
    await composer.evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await shot('703-draft-local-variants');
  });

  await step('Prüfen & freigeben → im Mailprogramm öffnen', async () => {
    const composer = page.locator('.mi-reader .md-composer');
    await composer.getByRole('button', { name: 'Prüfen & freigeben' }).click();
    await page.locator('.modal').getByRole('button', { name: 'Freigeben' }).click();
    await composer.locator('.md-release').waitFor();
    const href = await composer.getByRole('link', { name: 'Im Mailprogramm öffnen' }).getAttribute('href');
    assert.match(href, /^mailto:lea\.sommer@nordlicht\.example\?subject=AW%3A%20Pr%C3%A4sentation%20f%C3%BCr%20Montag&body=Hallo%20Lea/);
    const eml = await api.get(`${BASE}${await composer.getByRole('link', { name: '.eml laden' }).getAttribute('href')}`);
    assert.equal(eml.status(), 200);
    assert.match(await eml.text(), /X-Unsent: 1/);
    await composer.locator('.md-release').evaluate((el) => el.scrollIntoView({ block: 'end' }));
    await shot('704-draft-approved-mail-program');
  });

  await step('Ganze Seite: Entwurf neben der ursprünglichen Mail', async () => {
    const drafts = await (await api.get(`${BASE}/api/mails/entwuerfe`)).json();
    const reply = drafts.items.find((d) => d.kind === 'allen');
    await page.goto(`${BASE}/#/mails/entwurf/${reply.id}`);
    await page.locator('.md-original', { hasText: 'Ursprüngliche Mail' }).waitFor();
    await page.locator('.md-composer').getByRole('textbox', { name: 'Neu formulieren mit Anweisung' }).waitFor();
    await shot('705-entwurf-seite-mit-original');
  });

  await step('Neue Mail vorformulieren', async () => {
    await page.goto(`${BASE}/#/mails/neu`);
    await page.getByRole('textbox', { name: 'An', exact: true }).fill('Herr Brandt <brandt@kunde.example>');
    await page.getByRole('textbox', { name: 'Worum geht es?' }).fill('Neuer Termin für die Abnahme ist der 3.12. um 10 Uhr, bitte kurz bestätigen');
    await page.waitForTimeout(200);
    await shot('706-draft-new-mail');
    await page.getByRole('button', { name: 'Entwurf schreiben lassen' }).click();
    await page.locator('.md-composer').getByText('Lokal · Qwen 3 8B').waitFor();
    assert.equal(await page.locator('.md-composer').getByRole('textbox', { name: 'Betreff', exact: true }).inputValue(), 'Neuer Termin');
  });

  await step('Entwürfe-Liste mit Unterschrift und Ton', async () => {
    await page.goto(`${BASE}/#/mails/entwuerfe`);
    await page.locator('.md-card').nth(2).waitFor();
    assert.equal(await page.locator('.md-card').count(), 3);
    await page.locator('.md-card.st-freigegeben', { hasText: 'Präsentation' }).waitFor();
    await shot('707-draft-list');
  });

  await step('Im Chat: „Antworte Anna …“ – Entwurf, nichts gesendet', async () => {
    await page.goto(`${BASE}/#/chat`);
    const box = page.getByRole('textbox', { name: /Nachricht/ }).first();
    await box.fill('Antworte bitte Anna auf ihre Rückfrage zum Vertrag: die Seite kommt bis 12.12. zurück, förmlich.');
    await box.press('Enter');
    await page.locator('.msg.assistant', { hasText: 'noch nicht gesendet' }).last().waitFor({ timeout: 20000 });
    await page.locator('.msg.assistant', { hasText: 'Guten Tag Frau Berg' }).last().waitFor();
    await page.waitForTimeout(400);
    await shot('708-chat-draft');
    const drafts = await (await api.get(`${BASE}/api/mails/entwuerfe`)).json();
    const chat = drafts.items.find((d) => d.author === 'chat');
    assert.ok(chat && chat.status === 'entwurf', 'Entwurf aus dem Chat bleibt Entwurf');
  });

  await step('Auf dem iPhone', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE', storageState: await context.storageState() });
    const phonePage = await phone.newPage();
    phonePage.on('pageerror', (error) => errors.push(error.message));
    await phonePage.goto(`${BASE}/#/mails/posteingang`);
    await phonePage.locator('.mi-row').first().waitFor();
    await phonePage.waitForTimeout(600);
    await phonePage.screenshot({ path: join(SHOTS, '709-phone-inbox.png') });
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
