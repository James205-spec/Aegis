// Shared frame for the UI tests around comparing and testing local models: starts a server script, signs in, takes
// screenshots, checks phone and English. Used by arena.mjs and the model test flows.
import { spawn } from 'node:child_process';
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
const SHOTS = join(ROOT, 'docs/screenshots');
const ADMIN = { name: 'Robin Falk', email: 'robin@nordlicht.example', password: 'Nordlicht-Admin-2026' };

export async function run({ server: script, port, env = {}, flows }) {
  const PORT = process.env.AEGIS_E2E_PORT || String(port);
  const BASE = `http://127.0.0.1:${PORT}`;
  const work = mkdtempSync(join(tmpdir(), 'aegis-modelle-'));
  mkdirSync(SHOTS, { recursive: true });
  let passed = 0;
  let log = '';
  const step = async (name, fn) => {
    try { await fn(); passed += 1; console.log(`  ✓ ${name}`); } catch (error) { console.error(`  ✗ ${name}`); throw error; }
  };
  const server = spawn(PYTHON, [script], {
    cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'],
    env: { ...process.env, HOME: join(work, 'home'), AEGIS_DATA_DIR: join(work, 'data'), AEGIS_PORT: PORT, AEGIS_HOST: '127.0.0.1', AEGIS_DEMO_DELAY: '0', ...env },
  });
  server.stdout.on('data', (d) => { log += d; });
  server.stderr.on('data', (d) => { log += d; });
  let browser;
  try {
    for (let i = 0; i < 200; i += 1) {
      try { if ((await fetch(`${BASE}/api/health`)).ok) break; } catch { /* not ready yet */ }
      await new Promise((r) => setTimeout(r, 150));
    }
    browser = await chromium.launch();
    const context = await browser.newContext({ viewport: { width: 1480, height: 1000 }, deviceScaleFactor: 2, colorScheme: 'dark', locale: 'de-DE' });
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', (error) => errors.push(error.message));
    const api = context.request;
    assert.equal((await api.post(`${BASE}/api/auth/setup`, { data: ADMIN })).status(), 200);
    await api.put(`${BASE}/api/settings`, { data: { company_name: 'Nordlicht GmbH', llm_provider: 'demo', embed_provider: 'lokal', embed_model: 'hash-384' } });
    const noToast = (p) => p.waitForFunction(() => !document.querySelector('.toast'), null, { timeout: 15000 });
    const shot = async (name, target, block = 'center', p = page) => {
      await noToast(p);
      if (target) await target.evaluate((el, b) => el.scrollIntoView({ block: b, behavior: 'instant' }), block);
      if (p === page) await p.mouse.move(5, 5);
      await p.waitForTimeout(500);
      await p.screenshot({ path: join(SHOTS, `${name}.png`) });
    };
    const json = async (path, body, method = body ? 'post' : 'get') => {
      const response = await api[method](`${BASE}/api${path}`, body ? { data: body } : {});
      assert.ok(response.ok(), `${method} ${path}: ${response.status()} ${await response.text()}`);
      return response.json();
    };
    const phone = async (colorScheme, fn) => {
      const ctx = await browser.newContext({ ...devices['iPhone 15 Pro'], viewport: { width: 402, height: 874 }, colorScheme, locale: 'de-DE', storageState: { cookies: (await context.storageState()).cookies, origins: [] } });
      const p = await ctx.newPage();
      p.on('pageerror', (error) => errors.push(error.message));
      await fn(p);
      const wide = await p.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
      assert.ok(wide <= 1, `page is ${wide}px wider than the phone`);
      await ctx.close();
    };
    const english = async (fn) => {
      await api.put(`${BASE}/api/sprache`, { data: { sprache: 'en' } });
      await page.reload();
      await fn();
      await api.put(`${BASE}/api/sprache`, { data: { sprache: 'de' } });
      await page.reload();
    };
    await flows({ step, page, api, json, shot, phone, english, BASE, assert });
    assert.deepEqual(errors, [], errors.join('\n'));
    console.log(`${passed} flows passed.`);
  } catch (error) {
    console.error(error);
    console.error('--- Server ---\n', log.slice(-4000));
    process.exitCode = 1;
  } finally {
    await browser?.close();
    const gone = new Promise((done) => { if (server.exitCode !== null || server.signalCode) done(); else server.once('exit', done); });
    server.kill();
    await gone;  // the next run may use the same port
    rmSync(work, { recursive: true, force: true });
  }
}
