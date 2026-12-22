// Oberflächentest „Trading“ (2026-12-10: Solana-Wallet, Trading-Seite mit Sniper für Meme-Coins, viele Graphen,
// Grenzen zum Einstellen, Modell wählbar). Dienste sind nachgestellt (e2e/serve_trading.py → tests/trading_fixtures.py).
//   node e2e/trading.mjs        (Screenshots 1040–1063; 1056–1063 seit 0.78.0: Tempo, Ketten-Scan, Wal-Radar, Suche)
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
const PORT = process.env.AEGIS_E2E_PORT || '8875';
const BASE = `http://127.0.0.1:${PORT}`;
const SHOTS = join(ROOT, 'docs/screenshots');
const work = mkdtempSync(join(tmpdir(), 'aegis-trading-'));
mkdirSync(SHOTS, { recursive: true });
const PHRASE = 'abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon about';
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

const server = spawn(PYTHON, [join(ROOT, 'e2e/serve_trading.py')], {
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
    const response = await context.request.fetch(url, { method, data, headers: { Origin: BASE }, timeout: 180000 });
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

  console.log('Ægis Trading');
  await step('Übersicht: Kennzahlen, Kontowert, Grenzen, Kandidaten – Papierhandel ist Standard', async () => {
    await call('POST', '/auth/setup', ADMIN);
    await call('PUT', '/settings', { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' });
    seeded = await call('POST', '/e2e/trading');
    await page.goto(`${BASE}/#/trading`);
    await page.locator('.tr-kpis').waitFor();
    assert.equal(await page.locator('nav a[href="#/trading"]').count() > 0, true, 'Trading fehlt in der Navigation');
    const text = await page.locator('.tr-page').innerText();
    assert.match(text, /Papiergeld/);
    assert.match(text, /Sniper läuft/);
    assert.ok(await page.locator('.tr-svg').count() >= 3, 'zu wenige Graphen');
    assert.equal(await page.locator('.tr-gauge').count(), 4);
    await shot('1040-trading-uebersicht');
    await page.locator('.tr-gauges').evaluate((el) => el.closest('.tr-panel').scrollIntoView({ block: 'start' }));
    await page.evaluate(() => document.querySelector('main').scrollBy(0, -20));
    await shot('1041-trading-grenzen-graphen');
    await page.locator('.tr-cands').evaluate((el) => el.closest('.tr-panel').scrollIntoView({ block: 'start' }));
    await shot('1053-trading-kandidaten');
    await page.locator('.tr-svg').first().evaluate((el) => el.scrollIntoView({ block: 'center' }));
  });

  await step('Tooltip am Kontowert', async () => {
    const svg = page.locator('.tr-chart .tr-svg').first();
    const box = await svg.boundingBox();
    await page.mouse.move(box.x + box.width * 0.6, box.y + box.height * 0.5);
    await page.locator('.tr-tip:not([hidden])').first().waitFor();
    assert.match(await page.locator('.tr-tip:not([hidden])').first().innerText(), /Kontowert/);
  });

  await step('Probelauf: Übungsmarkt-Auswertung (was steckte hinter den Coins)', async () => {
    await go(`#/trading?lauf=${seeded.probe}`);
    await page.locator('.tr-page a.back').waitFor();
    const text = await page.locator('.tr-page').innerText();
    assert.match(text, /Was steckte wirklich dahinter/);
    await page.locator('.tr-hbars').last().evaluate((el) => el.closest('.tr-panel').scrollIntoView({ block: 'center' }));
    await shot('1042-trading-probelauf');
  });

  await step('Einstellungen: Grenzen senken geht sofort, Lockern braucht das Passwort', async () => {
    await go('#/trading/einstellungen');
    await page.locator('.tr-settings').waitFor();
    await shot('1043-trading-grenzen');
    // senken: Einsatz 10 → 8 $
    await page.locator('input[name="einsatz_usd"]').fill('8');
    const before = await page.locator('.tr-settings').elementHandle();
    await page.locator('.tr-savebar .btn').click();
    await page.waitForFunction((el) => !el.isConnected, before);  // Seite neu gezeichnet
    let cfg = (await call('GET', '/trading')).einstellungen;
    assert.equal(cfg.einsatz_usd, 8);
    // lockern: Stop-Loss 15 → 30 % → Tresor-Blatt
    await page.locator('input[name="stop_loss_pct"]').fill('30');
    await page.locator('.tr-savebar .btn').click();
    await page.locator('.modal input[name="tresor-passwort"]').waitFor();
    await shot('1044-trading-lockern-passwort');
    await page.locator('.modal input[name="tresor-passwort"]').fill(ADMIN.password);
    const before2 = await page.locator('.tr-settings').elementHandle();
    await page.locator('.modal .btn', { hasText: 'Entsperren' }).click();
    await page.waitForFunction((el) => !el.isConnected, before2);
    cfg = (await call('GET', '/trading')).einstellungen;
    assert.equal(cfg.stop_loss_pct, 30);
    await call('PUT', '/trading/einstellungen', { werte: { stop_loss_pct: 15, einsatz_usd: 10 } });
  });

  await step('Modell-Empfehlung und Echtgeld-Freischaltung (Passwort + ECHT)', async () => {
    await go('#/trading/einstellungen');
    await page.locator('.tr-reco').waitFor();
    await page.locator('.tr-reco').evaluate((el) => el.scrollIntoView({ block: 'center' }));
    await shot('1045-trading-modell-empfehlung');
    await page.locator('.tr-echt .btn', { hasText: 'Echten Handel freischalten' }).click();
    await page.locator('.modal input[name="echt-wort"]').waitFor();
    await page.locator('.modal input[name="echt-passwort"]').fill(ADMIN.password);
    await page.locator('.modal input[name="echt-wort"]').fill('ECHT');
    await shot('1046-trading-echt-freischalten');
    await page.locator('.modal .btn', { hasText: 'Freischalten' }).click();
    await page.locator('.tr-echt.on').waitFor();
    const data = await call('GET', '/trading');
    assert.equal(data.einstellungen.handel, 'echt');
    assert.equal(data.einstellungen.aktiv, false, 'nach dem Freischalten darf der Sniper nicht von selbst laufen');
    await call('DELETE', '/trading/echt');
  });

  await step('Probeläufe: Vergleich und neuer Probelauf', async () => {
    await go('#/trading/probelauf');
    await page.locator('.tr-runs li').first().waitFor();
    await shot('1047-trading-probelaeufe');
    await page.locator('select[name="stunden"]').selectOption('6');
    await page.locator('.btn', { hasText: 'Probelauf starten' }).click();
    await page.waitForFunction(() => location.hash.includes('lauf=probe-'), null, { timeout: 30000 });
    await page.locator('.tr-kpis').waitFor();
  });

  await step('0.78.0: Tempo, Einstiegsarten, Ablehnungsgründe und Wal-Radar in der Übersicht', async () => {
    await go(`#/trading?lauf=${seeded.probe}`);
    await page.locator('.tr-tempo').waitFor();
    const text = await page.locator('.tr-page').innerText();
    assert.match(text, /Tempo: Sniper gegen Mensch/);
    assert.match(text, /Mensch mit App/);
    assert.match(text, /Ergebnis je Einstiegsart/);
    assert.match(text, /Warum abgelehnt wurde/);
    assert.match(text, /Stirbt auf der Kurve/);
    await page.locator('.tr-tempo').evaluate((el) => el.closest('.tr-panel').scrollIntoView({ block: 'start' }));
    await page.evaluate(() => document.querySelector('main').scrollBy(0, -20));
    await shot('1056-trading-tempo-einstiegsarten');
    await page.locator('.tr-hbars').first().evaluate((el) => el.closest('.tr-panel').scrollIntoView({ block: 'start' }));
    await page.evaluate(() => document.querySelector('main').scrollBy(0, -20));
    await shot('1057-trading-probelauf-arten');
  });

  await step('0.78.0: Einstellungen Einstieg, Ketten-Scan, Tempo', async () => {
    await go('#/trading/einstellungen');
    await page.locator('input[name="strategie.snipe"]').waitFor({ state: 'attached' });
    assert.equal(await page.locator('input[name="strategie.snipe"]').isChecked(), true, 'Sniper ist jetzt Standard');
    assert.equal(await page.locator('input[name="filter.max_cluster_pct"]').inputValue(), '8');
    await page.locator('input[name="strategie.min_kurve_pct"]').evaluate((el) => el.closest('.tr-form').scrollIntoView({ block: 'start' }));
    await page.evaluate(() => document.querySelector('main').scrollBy(0, -20));
    await shot('1058-trading-einstieg-ketten-scan');
  });

  await step('0.78.0: alte Werte → Hinweis „empfohlene Werte“, übernehmen', async () => {
    await call('POST', '/tresor/entsperren', { password: ADMIN.password });
    await call('PUT', '/trading/einstellungen', { werte: { take_profit_pct: 40, filter: { max_cluster_pct: 15 }, strategie: { snipe: false, min_kurve_pct: 15 } } });
    await go('#/trading/probelauf');
    await go('#/trading');
    await page.locator('.tr-reco-bar').waitFor();
    await page.evaluate(() => document.querySelector('main').scrollTo(0, 0));
    await shot('1059-trading-empfohlene-werte');
    await page.locator('.tr-reco-bar .btn', { hasText: 'Übernehmen' }).click();
    await page.waitForFunction(() => !document.querySelector('.tr-reco-bar'), null, { timeout: 10000 });
    const cfg = (await call('GET', '/trading')).einstellungen;
    assert.equal(cfg.take_profit_pct, 80);
    assert.equal(cfg.strategie.snipe, true);
  });

  await step('0.78.0: Parameter-Suche auf der Probelauf-Seite', async () => {
    await go('#/trading/probelauf');
    await page.locator('.tr-search-steps').waitFor();
    const text = await page.locator('.tr-page').innerText();
    assert.match(text, /Parameter-Suche/);
    assert.match(text, /Letztes Ergebnis/);
    await page.locator('.tr-search-steps').evaluate((el) => el.closest('.tr-form').scrollIntoView({ block: 'start' }));
    await page.evaluate(() => document.querySelector('main').scrollBy(0, -20));
    await shot('1060-trading-parameter-suche');
  });

  await step('0.78.0: Wal-Radar – Liste, folgen nur mit Passwort, Aktionen per langem Drücken', async () => {
    await call('POST', '/tresor/sperren');
    await go('#/trading/wale');
    await page.locator('.tr-whales li').first().waitFor();
    assert.match(await page.locator('.tr-page h1').innerText(), /Wal-Radar/);
    assert.equal(await page.locator('.tr-page a.back').count(), 1);
    await shot('1061-trading-wal-radar');
    await page.locator('input[name="wal-adresse"]').fill('7EcDhSYGxXyscszYEp35KHN8vvw3svAuLKTzXwCFLtV');
    await page.locator('.tr-whale-add .btn', { hasText: 'Folgen' }).click();
    await page.locator('.modal input[name="tresor-passwort"]').waitFor();
    await page.locator('.modal input[name="tresor-passwort"]').fill(ADMIN.password);
    await page.locator('.modal .btn', { hasText: 'Entsperren' }).click();
    await page.waitForFunction(() => [...document.querySelectorAll('.tr-whales code')].some((c) => c.textContent.startsWith('7EcD')), null, { timeout: 10000 });
    const wale = (await call('GET', '/trading')).wale;
    assert.ok(wale.some((w) => w.adresse.startsWith('7EcD') && w.status === 'folgen_hand'));
  });

  await step('Solana-Wallet anlegen (Formular) und Guthaben mit Token', async () => {
    await go('#/skills/geld');
    await page.locator('.btn', { hasText: 'Wallet oder Konto' }).click();
    await page.locator('.sheet button, .action-sheet button', { hasText: 'Solana-Wallet importieren' }).first().click();
    await page.locator('.modal textarea[name="phrase"]').waitFor();
    await shot('1048-solana-wallet-anlegen');
    // Recovery Phrase: einfügen, Adressen anzeigen, zweites Konto wählen
    await page.locator('.modal textarea[name="phrase"]').fill(PHRASE);
    assert.match(await page.locator('.sk-phrase-count').innerText(), /12 Wörter ✓/);
    await page.locator('.modal .btn', { hasText: 'Adressen anzeigen' }).click();
    await page.locator('.sk-phrase-accounts li').first().waitFor();
    await page.locator('.sk-phrase-accounts li', { hasText: 'Konto 2 · Phantom' }).click();
    await page.locator('.modal input[name="name"]').fill('Phantom Konto 2');
    await page.locator('.sk-phrase-accounts li.active').scrollIntoViewIfNeeded();
    await shot('1054-solana-recovery-phrase');
    await page.locator('.modal .btn', { hasText: 'Anlegen' }).click();
    await page.waitForFunction(() => location.hash.includes('#/skills/wallet/'));
    const made = (await call('GET', '/tresor')).wallets.find((w) => w.name === 'Phantom Konto 2');
    assert.equal(made.address, 'Hh8QwFUA6MtVu1qAoq12ucvFHNwCcVTV7hpWjeY1Hztb');
    await go(`#/skills/wallet/${seeded.wallet}`);
    await page.locator('.sk-balance-items').waitFor();
    assert.match(await page.locator('.sk-balance').innerText(), /SOL/);
    await shot('1049-solana-wallet');
  });

  await step('Hell: Übersicht', async () => {
    const light = await browser.newContext({ viewport: { width: 1480, height: 1000 }, deviceScaleFactor: 2, colorScheme: 'light', locale: 'de-DE', storageState: await context.storageState() });
    const p = await light.newPage();
    p.on('pageerror', (error) => errors.push(error.message));
    await p.goto(`${BASE}/#/trading`);
    await p.locator('.tr-kpis').waitFor();
    await p.evaluate(() => document.documentElement.setAttribute('data-theme', 'light'));
    await shot('1050-trading-hell', {}, p);
    await light.close();
  });

  await step('Handy: Übersicht und Grenzen, nichts ragt seitlich heraus', async () => {
    const ctx = await browser.newContext({ ...devices['iPhone 15 Pro'], colorScheme: 'dark', locale: 'de-DE', storageState: await context.storageState() });
    const p = await ctx.newPage();
    p.on('pageerror', (error) => errors.push(error.message));
    await p.goto(`${BASE}/#/trading`);
    await p.locator('.tr-kpis').waitFor();
    await shot('1051-handy-trading', {}, p);
    for (const hash of ['#/trading', '#/trading/einstellungen', '#/trading/probelauf', '#/trading/wale', `#/trading?lauf=${seeded.probe}`]) {
      await go(hash, p);
      await p.waitForTimeout(700);
      const wide = await p.evaluate(() => { const m = document.querySelector('main'); return { sw: m.scrollWidth, cw: m.clientWidth, doc: document.documentElement.scrollWidth, vw: innerWidth, zu_breit: [...m.querySelectorAll('*')].filter((e) => e.getBoundingClientRect().right > innerWidth + 1).slice(0, 6).map((e) => `${e.tagName}.${e.className}`) }; });
      assert.ok(wide.sw <= wide.cw + 1 && wide.doc <= wide.vw + 1, `${hash} ist breiter als der Bildschirm: ${JSON.stringify(wide)}`);
    }
    await go('#/trading/einstellungen', p);
    await p.locator('.tr-settings').waitFor();
    await shot('1052-handy-trading-grenzen', {}, p);
    await go('#/trading/wale', p);
    await p.locator('.tr-whales li').first().waitFor();
    const wb = await p.locator('.tr-whales li').first().boundingBox();
    const cdp = await ctx.newCDPSession(p);
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x: wb.x + wb.width / 2, y: wb.y + wb.height / 2 }] });
    await p.waitForTimeout(650);
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
    await p.locator('.sheet button, .action-sheet button', { hasText: 'Nur beobachten' }).first().waitFor();
    await shot('1062-handy-wal-aktionen', {}, p);
    await p.keyboard.press('Escape');
    await go(`#/trading?lauf=${seeded.probe}`, p);
    await p.locator('.tr-tempo').waitFor();
    await p.locator('.tr-tempo').evaluate((el) => el.closest('.tr-panel').scrollIntoView({ block: 'start' }));
    await shot('1063-handy-trading-tempo', {}, p);
    await go('#/skills/geld', p);
    await p.locator('.btn', { hasText: 'Wallet oder Konto' }).click();
    await p.locator('.sheet button, .action-sheet button', { hasText: 'Solana-Wallet importieren' }).first().click();
    await p.locator('.modal textarea[name="phrase"]').fill(PHRASE);
    await p.locator('.modal .btn', { hasText: 'Adressen anzeigen' }).click();
    await p.locator('.sk-phrase-accounts li').first().waitFor();
    await p.locator('.sk-phrase-accounts').scrollIntoViewIfNeeded();
    await shot('1055-handy-recovery-phrase', {}, p);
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
