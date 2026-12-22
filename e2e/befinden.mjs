// Oberflächentest „Befinden“ im WhatsApp-Agenten: Zustimmung, Verlauf aus eigenen Nachrichten, Selbsteinschätzung,
// Arbeitszeit vom iPhone (nur „angekommen“/„gegangen“), Vergleich, Hilfe in der Krise, Zustimmung zurückziehen.
// Aufruf:  node e2e/befinden.mjs        (Screenshots nach docs/screenshots/110-…117-…)
import { spawn, execFileSync } from 'node:child_process';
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
const PORT = process.env.AEGIS_E2E_PORT || '8807';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-befinden-'));
mkdirSync(SHOTS, { recursive: true });
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

let passed = 0;
const step = async (name, fn) => {
  try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) { console.error(`  ✗ ${name}`); throw error; }
};

let log = '';
const server = spawn(PYTHON, ['-m', 'aegis'], {
  cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
  env: { ...process.env, AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0' },
});
server.stdout.on('data', (d) => { log += d; });
server.stderr.on('data', (d) => { log += d; });

// Beispieldaten: 18 Wochen Chat mit zwei gedrückten Phasen, passende Arbeitszeiten, ein Chat mit einem Satz in großer Not
execFileSync(PYTHON, ['-c', `import datetime as dt, json, os, sys
from tests import social_fixtures as fx, wellbeing_fixtures as wf
name, data = wf.export()
open(os.path.join(sys.argv[1], 'timo.txt'), 'wb').write(data)
json.dump(wf.work_days(), open(os.path.join(sys.argv[1], 'arbeit.json'), 'w'))
when = fx.TODAY - dt.timedelta(days=2)
lines = [(when, fx.ME, 'ich will manchmal einfach nicht mehr leben'), (when + dt.timedelta(minutes=3), 'Lukas', 'ich bin da. ruf mich an, egal wann')]
open(os.path.join(sys.argv[1], 'lukas.txt'), 'wb').write(fx._render(lines, ios=True).encode())`, work], { cwd: ROOT });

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
  page.on('pageerror', (error) => errors.push(error.message));
  const api = context.request;
  const shot = async (name, target) => {
    if (target) await target.evaluate((el) => (el.closest('section') || el).scrollIntoView({ block: 'start', behavior: 'instant' }));
    await page.mouse.move(5, 5);
    await page.waitForTimeout(500);
    await page.screenshot({ path: join(SHOTS, `${name}.png`) });
  };
  const importChat = async (file, title, relation) => {
    const preview = await (await api.post(`${BASE}/api/whatsapp/import`, { multipart: { file: { name: title, mimeType: 'text/plain', buffer: readFileSync(join(work, file)) } } })).json();
    const done = await api.post(`${BASE}/api/whatsapp/import/${preview.token}`, { data: { me_name: 'Robin', relation } });
    assert.equal(done.status(), 200, await done.text());
  };

  await step('Konto anlegen und Chat mit Timo importieren', async () => {
    assert.equal((await api.post(`${BASE}/api/auth/setup`, { data: ADMIN })).status(), 200);
    await api.put(`${BASE}/api/settings`, { data: { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' } });
    await importChat('timo.txt', 'WhatsApp Chat mit Timo.txt', 'freunde');
  });

  await step('Ohne Zustimmung wird nichts gerechnet', async () => {
    await page.goto(`${BASE}/#/whatsapp`);
    await page.getByRole('link', { name: 'Befinden' }).click();
    await page.getByRole('heading', { name: 'Wie geht es mir?' }).waitFor();
    await page.getByRole('heading', { name: 'Bevor es losgeht' }).waitFor();
    assert.equal(await page.locator('.bf-chart').count(), 0);
    assert.ok(await page.getByRole('button', { name: 'Einverstanden und starten' }).isDisabled());
    await page.getByRole('link', { name: '0800 111 0 111' }).waitFor();
    await page.getByLabel('Ich möchte, dass Ægis meine eigenen Nachrichten so auswertet.').check();
    await shot('110-befinden-zustimmung');
    await page.getByRole('button', { name: 'Einverstanden und starten' }).click();
    await page.getByRole('heading', { name: 'Verlauf über die Wochen' }).waitFor();
  });

  await step('Arbeitszeiten: von Hand nachtragen und vom iPhone melden – ohne Ortsdaten', async () => {
    for (const item of JSON.parse(readFileSync(join(work, 'arbeit.json'), 'utf8'))) {
      assert.equal((await api.post(`${BASE}/api/whatsapp/befinden/arbeit`, { data: item })).status(), 200);
    }
    await page.reload();
    await page.getByRole('heading', { name: 'Arbeitszeit vom iPhone erfassen' }).waitFor();
    await page.locator('.switch', { has: page.getByRole('switch', { name: 'Meldungen vom iPhone annehmen' }) }).click();
    const arrive = await page.getByLabel('Adresse für „Ankunft“').inputValue();
    const leave = await page.getByLabel('Adresse für „Verlassen“').inputValue();
    assert.match(arrive, new RegExp(`^${BASE}/api/whatsapp/befinden/ort/[\\w-]{30,}/ankunft$`));
    await shot('114-befinden-iphone-einrichten', page.getByRole('heading', { name: 'Arbeitszeit vom iPhone erfassen' }));
    // Das „iPhone“: eine Anfrage ohne Anmeldung und ohne Inhalt
    const phoneCall = await fetch(arrive, { method: 'POST' });
    assert.equal(phoneCall.status, 200);
    assert.match((await phoneCall.json()).meldung, /^Arbeitsbeginn \d\d:\d\d notiert\.$/);
    assert.equal((await fetch(arrive.replace(/ort\/[\w-]+/, 'ort/falscher-code'), { method: 'POST' })).status, 404);
    await page.reload();
    await page.getByText(/seit \d\d:\d\d Uhr bei der Arbeit/).waitFor();
    assert.equal((await fetch(leave, { method: 'POST' })).status, 200);
  });

  await step('Übersicht: Stand im Vergleich mit sich selbst, Selbsteinschätzung, Vorschläge', async () => {
    await page.reload();
    await page.getByRole('heading', { name: /Seit \d Wochen unter Ihrem üblichen Bereich/ }).waitFor();
    await page.getByLabel('Notiz').fill('Wenig geschlafen, abends Spaziergang');
    await page.getByRole('button', { name: 'eher schlecht' }).click();
    await page.getByText('Notiert.').waitFor();
    // Die Meldung erscheint vor dem Neuzeichnen der Seite – auf den gedrückten Knopf warten
    await page.locator('button[aria-pressed="true"]', { hasText: 'eher schlecht' }).waitFor();
    await page.getByText('Sprechen Sie mit jemandem darüber').waitFor();
    await page.getByText('Termin über 116 117').waitFor();
    const text = await page.locator('.bf-page').innerText();
    assert.ok(!/Depression|depressiv|Diagnose:/.test(text.replace(/keine Diagnose/g, '')), 'keine Diagnose-Begriffe in der Oberfläche');
    await shot('111-befinden-uebersicht');
  });

  await step('Verlauf mit üblichem Bereich und gedrückten Phasen, Themen je Woche', async () => {
    assert.ok(await page.locator('.bf-phase').count() >= 5, 'gedrückte Wochen sind hinterlegt');
    assert.ok(await page.locator('.bf-checkin').count() >= 1, 'Selbsteinschätzung als Raute');
    await page.getByRole('heading', { name: 'Welche Themen auftauchen' }).waitFor();
    await shot('112-befinden-verlauf', page.getByRole('heading', { name: 'Verlauf über die Wochen' }));
  });

  await step('Arbeitszeit neben Stimmung – als Beobachtung, nicht als Ursache', async () => {
    await page.getByText('In Wochen mit mehr Arbeitsstunden klangen Ihre Nachrichten im Schnitt gedrückter').waitFor();
    await page.getByText('sagt nichts über Ursache und Wirkung').waitFor();
    assert.ok(await page.locator('.bf-hours').count() >= 15);
    await page.getByRole('heading', { name: 'Gedrücktere Phasen' }).waitFor();
    await shot('113-befinden-arbeitszeit', page.getByRole('heading', { name: 'Arbeitszeit und Stimmung' }));
    await shot('115-befinden-hilfe-und-daten', page.getByRole('heading', { name: 'Wenn es Ihnen schlecht geht' }));
  });

  await step('Klingt etwas nach großer Not, steht die Hilfe ganz oben', async () => {
    await importChat('lukas.txt', 'WhatsApp Chat mit Lukas.txt', 'freunde');
    await page.reload();
    await page.getByRole('heading', { name: 'Sie müssen da nicht allein durch' }).waitFor();
    const first = await page.locator('.bf-page > section').first().getAttribute('class');
    assert.match(first, /bf-help urgent/);
    for (const number of ['0800 111 0 111', '116 117', '112']) await page.locator('.bf-help.urgent').getByRole('link', { name: number, exact: true }).waitFor();
    assert.equal(await page.locator('.bf-help.urgent').getByRole('link', { name: '112', exact: true }).getAttribute('href'), 'tel:112');
    assert.ok(!(await page.locator('.bf-help.urgent').innerText()).includes('nicht mehr leben'), 'die eigenen Sätze werden nicht vorgehalten');
    await shot('116-befinden-hilfe-in-der-krise', page.locator('.wa-nav'));
  });

  await step('Auf dem iPhone', async () => {
    const phone = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE', storageState: await context.storageState() });
    const phonePage = await phone.newPage();
    phonePage.on('pageerror', (error) => errors.push(error.message));
    await phonePage.goto(`${BASE}/#/whatsapp/befinden`);
    await phonePage.getByRole('heading', { name: 'Verlauf über die Wochen' }).waitFor();
    await phonePage.getByRole('heading', { name: 'Wie geht es Ihnen heute?' }).scrollIntoViewIfNeeded();
    await phonePage.waitForTimeout(600);
    await phonePage.screenshot({ path: join(SHOTS, '117-handy-befinden.png') });
    await phone.close();
  });

  await step('Zustimmung zurückziehen löscht alles', async () => {
    await page.getByRole('button', { name: 'Zustimmung zurückziehen und alles löschen' }).click();
    await page.getByRole('button', { name: 'Alles löschen', exact: true }).click();
    await page.getByRole('heading', { name: 'Bevor es losgeht' }).waitFor();
    const data = await (await api.get(`${BASE}/api/whatsapp/befinden`)).json();
    assert.equal(data.consent, false);
    assert.equal(data.weeks, undefined);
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
