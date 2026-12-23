// Loaded in front of every flow by e2e/changed.mjs (node --import): the flows stay as they are, but when they only check
//   AEGIS_E2E_SHOTS=/folder   screenshots go there instead of docs/screenshots, so a check changes no file of the repository
//   AEGIS_E2E_ENGLISH=1       pictures show the English interface although the flow clicks through the German one (e2e/lib-english.mjs)
//   AEGIS_E2E_SCALE=1         pages render at this scale instead of 2 – the software renderer needs a fraction of the time
import { createRequire } from 'node:module';
import { mkdirSync } from 'node:fs';
import { basename, dirname, join, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

const { chromium } = createRequire(import.meta.url)('playwright');
const REPO_SHOTS = resolve(dirname(fileURLToPath(import.meta.url)), '../docs/screenshots');
// The winter look comes by itself in December; pictures and colour checks are the same all year round without it
process.env.AEGIS_WINTER ??= 'aus';
const SHOTS = process.env.AEGIS_E2E_SHOTS || '';
const SCALE = Number(process.env.AEGIS_E2E_SCALE) || 0;
const { inEnglish } = process.env.AEGIS_E2E_ENGLISH ? await import('./lib-english.mjs') : {};
const patched = new WeakSet();
const translating = new WeakSet();

function patch(object, method, change) {
  const owner = Object.getPrototypeOf(object);
  if (!owner?.[method] || patched.has(owner[method])) return;
  const original = owner[method];
  owner[method] = function replaced(options, ...rest) { return original.call(this, change(options), ...rest); };
  patched.add(owner[method]);
}

const scaled = (options) => (SCALE && options?.deviceScaleFactor === 2 ? { ...options, deviceScaleFactor: SCALE } : options);
const redirected = (options) => {
  if (!SHOTS || !options?.path) return options;
  const path = resolve(String(options.path));
  return path.startsWith(REPO_SHOTS + sep) ? { ...options, path: join(SHOTS, basename(path)) } : options;
};

function speakEnglish(object, pageOf) {
  const owner = Object.getPrototypeOf(object);
  const original = owner.screenshot;
  if (translating.has(original)) return;
  owner.screenshot = async function translated(options, ...rest) {
    if (!options?.path) return original.call(this, options, ...rest);  // measured by the flow, not shown to anyone
    const shoot = (target) => (target === this ? original.call(this, options, ...rest) : target.screenshot(redirected(options), ...rest));
    // A locator may look for German words, which are gone once the page is English – so find its element first
    const target = await this.elementHandle?.() ?? this;
    return inEnglish(pageOf(this), () => shoot(target), basename(String(options?.path || '')));
  };
  translating.add(owner.screenshot);
}

const launch = chromium.launch;
chromium.launch = async function launchPatched(...args) {
  const browser = await launch.apply(this, args);
  if (SHOTS) mkdirSync(SHOTS, { recursive: true });
  patch(browser, 'newContext', scaled);
  patch(browser, 'newPage', scaled);
  // Page and Locator share their classes across all pages – one throw-away page is enough to reach them
  const context = await browser.newContext();
  const page = await context.newPage();
  patch(page, 'screenshot', redirected);
  patch(page.locator('html'), 'screenshot', redirected);
  if (inEnglish) {
    speakEnglish(page, (target) => target);
    speakEnglish(page.locator('html'), (target) => target.page());
  }
  await context.close();
  return browser;
};
