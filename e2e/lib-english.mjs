// English screenshots from the German flows: right before a picture is taken, every text on the page is replaced by the
// English one of the same catalogs the app uses (aegis/web/i18n, aegis/i18n), the invented demo data by
// e2e/english-demo.json; afterwards the page is German again and the flow goes on as if nothing had happened.
// Switched on with AEGIS_E2E_ENGLISH=1 (see e2e/preload.mjs). AEGIS_E2E_MISSING=/file.jsonl collects visible texts neither
// the catalogs nor the demo words know.
import { appendFileSync, readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const json = (path) => JSON.parse(readFileSync(join(HERE, path), 'utf8'));
const MISSING = process.env.AEGIS_E2E_MISSING || '';
const HOLE = /\{\w+\}/;
const LETTERS = /[A-Za-zÄÖÜäöüß]{2}/;

const demo = json('english-demo.json');           // { texts: {german: english}, words: {name: name}, data: {key or value in JSON: …},
                                                  //   pages: {part of the address: {word that means something else there: …}} }
const exact = new Map();
const templates = [];
const escape = (text) => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

function learn(german, english, weight) {
  if (!german || !english) return;
  german = german.trim();
  english = english.trim();
  if (!HOLE.test(german)) { if (!exact.has(german)) exact.set(german, english); return; }
  const parts = german.split(/\{(\w+)\}/);
  const fixed = parts.filter((_, i) => i % 2 === 0).join('');
  if (fixed.replace(/[\s.:,–·%-]/g, '').length < 2) return;
  const names = parts.filter((_, i) => i % 2);
  const value = LETTERS.test(fixed) && fixed.trim().split(/\s+/).length > 1 ? '([\\s\\S]*?)' : '(\\S*?)';
  const needle = parts.filter((_, i) => i % 2 === 0).sort((a, b) => b.length - a.length)[0];
  templates.push({ size: fixed.length + weight, needle, names, english,
    regex: new RegExp(`^${parts.map((part, i) => (i % 2 ? value : escape(part))).join('')}$`) });
  // Texts with elements inside (tNodes) reach the page in pieces: the pieces keep their order in most sentences
  const de = german.split(/\{\w+\}/);
  const en = english.split(/\{\w+\}/);
  const order = (text) => [...text.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).join();
  if (de.length === en.length && order(german) === order(english)) {
    de.forEach((piece, i) => { const key = piece.trim(); if (key.length > 3 && /\s|:/.test(key) && !pieces.has(key)) pieces.set(key, en[i].trim()); });
  }
}

const pieces = new Map();
for (const [german, english] of Object.entries(demo.texts)) learn(german, english, 1000);
for (const [german, english] of Object.entries(demo.data)) if (/ /.test(german)) learn(german, english, 1000);
{
  const de = json('../aegis/web/i18n/de.json');
  const en = json('../aegis/web/i18n/en.json');
  const votes = new Map();  // the same German text under several keys: the most frequent translation
  for (const key of Object.keys(de)) {
    const seen = votes.get(de[key]) || votes.set(de[key], new Map()).get(de[key]);
    seen.set(en[key], (seen.get(en[key]) || 0) + 1);
  }
  for (const [german, seen] of votes) learn(german, [...seen].sort((a, b) => b[1] - a[1])[0][0], 0);
}
for (const [german, english] of Object.entries(json('../aegis/i18n/en.json'))) learn(german, english, 0);
templates.sort((a, b) => b.size - a.size);

const MONTHS = { Januar: 'January', Februar: 'February', März: 'March', April: 'April', Mai: 'May', Juni: 'June', Juli: 'July', August: 'August',
  September: 'September', Oktober: 'October', November: 'November', Dezember: 'December', Jan: 'Jan', Feb: 'Feb', Mär: 'Mar', Apr: 'Apr', Jun: 'Jun',
  Jul: 'Jul', Aug: 'Aug', Sept: 'Sept', Sep: 'Sep', Okt: 'Oct', Nov: 'Nov', Dez: 'Dec' };
const DAYS = { Montag: 'Monday', Dienstag: 'Tuesday', Mittwoch: 'Wednesday', Donnerstag: 'Thursday', Freitag: 'Friday', Samstag: 'Saturday', Sonntag: 'Sunday',
  Mo: 'Mon', Di: 'Tue', Mi: 'Wed', Do: 'Thu', Fr: 'Fri', Sa: 'Sat', So: 'Sun' };
const words = Object.entries(demo.words).sort((a, b) => b[0].length - a[0].length)
  .map(([german, english]) => [new RegExp(`(?<![\\wäöüß])${escape(german)}(?![\\wäöüß])`, 'g'), english]);

/** Names of the demo world, dates and numbers the way the English interface writes them. */
function finish(text) {
  let out = text;
  for (const [regex, english] of words) out = out.replace(regex, english);
  out = out.replace(/\b(Montag|Dienstag|Mittwoch|Donnerstag|Freitag|Samstag|Sonntag)\b/g, (day) => DAYS[day]);
  out = out.replace(/\b(Mo|Di|Mi|Do|Fr|Sa|So)(?=[.,]+ ?\d)\.?/g, (_, day) => DAYS[day]);
  out = out.replace(/\b(\d{1,2})\. (Januar|Februar|März|April|Mai|Juni|Juli|August|September|Oktober|November|Dezember|Jan|Feb|Mär|Apr|Jun|Jul|Aug|Sept|Sep|Okt|Nov|Dez)\b\.?/g,
    (_, day, month) => `${day} ${MONTHS[month]}`);
  out = out.replace(/\b(\d{1,2})\. (?=(?:January|February|March|April|May|June|July|August|September|October|November|December)\b)/g, '$1 ');
  out = out.replace(/\b(Januar|Februar|März|Mai|Juni|Juli|Oktober|Dezember) (?=\d{4}\b)/g, (_, month) => `${MONTHS[month]} `);
  out = out.replace(/(?<![\d.])(\d{2})\.(\d{2})\.(\d{4})(?![\d.]*\d)/g, '$1/$2/$3').replace(/(?<![\d.])(\d{2})\.(\d{2})\.(?![\d])/g, '$1/$2');
  out = out.replace(/(\d{1,2}:\d{2}) Uhr\b/g, '$1').replace(/\bz\. ?B\. /g, 'e.g. ');
  out = out.replace(/(\d),(\d+e-?\d)/g, '$1.$2').replace(/(?<![\w.,/:-])(\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+,\d+)(?![\w/-]|[.,]\d)/g,
    (number) => /^\d{3}(\.\d{3}){3}$/.test(number) ? number : number.replace(/[.,]/g, (mark) => (mark === '.' ? ',' : '.')));
  return out.replace(/(\d)[ \u00a0\u202f]%/g, '$1%').replace(/(?<=\d ?)Std\.(?!\w)/g, 'h').replace(/(?<=\d ?)Min\.(?!\w)/g, 'min').replace(/(?<=\d ?)Sek\.(?!\w)/g, 'sec');
}

const GERMAN_ONLY = /[„“]([^„“”]*)[“”]/g;

function known(text, depth) {
  if (exact.has(text)) return exact.get(text);
  if (pieces.has(text)) return pieces.get(text);
  for (const entry of templates) {
    if (!text.includes(entry.needle)) continue;
    const match = entry.regex.exec(text);
    if (!match) continue;
    if (entry.size < 16 && match.slice(1).some((value) => value.length > 40)) continue;  // "{a} von {b}" is no pattern for a sentence
    const values = {};
    entry.names.forEach((name, i) => { values[name] = depth < 4 ? sentence(match[i + 1], depth + 1) ?? match[i + 1] : match[i + 1]; });
    return entry.english.replace(/\{(\w+)\}/g, (hole, name) => values[name] ?? hole);
  }
  return null;
}

/** The English text or null when nothing in it is known. */
function sentence(text, depth = 0) {
  const core = text.trim();
  if (!core || !LETTERS.test(core)) return null;
  const wrap = (done) => text.slice(0, text.indexOf(core)) + done + text.slice(text.indexOf(core) + core.length);
  const whole = known(core, depth);
  if (whole !== null) return wrap(whole);
  if (/[.:…]$/.test(core)) {
    const inner = known(core.slice(0, -1).trimEnd(), depth);
    if (inner !== null) return wrap(inner + core.slice(-1));
  }
  if (depth > 6) return null;
  const quoted = /^„([^„“]+)“$/s.exec(core);
  if (quoted) { const inner = sentence(quoted[1], depth + 1); return inner === null ? null : wrap(`“${inner}”`); }
  const symbol = /^([^\wÄÖÜäöü„(*]+)(.+)$/s.exec(core);
  if (symbol) { const rest = sentence(symbol[2], depth + 1); return rest === null ? null : wrap(symbol[1] + rest); }
  // "Sentence. · just now": a list of facts, each one on its own
  if (core.includes(' · ')) {
    const facts = core.split(' · ').map((fact) => [fact, sentence(fact, depth + 1)]);
    if (facts.some(([, english]) => english !== null)) return wrap(facts.map(([fact, english]) => english ?? fact).join(' · '));
  }
  // Several sentences: the longest run that is known as one text first
  const spoken = core.split(/((?<=[.!?…:](?:\*\*)?)\s+(?=[A-ZÄÖÜ„*\d]))/);
  if (spoken.length > 1) {
    const done = [];
    let hit = false;
    for (let i = 0; i < spoken.length;) {
      let last = spoken.length;
      let english = null;
      for (; last > i; last -= 2) {
        const run = spoken.slice(i, last).join('');
        english = last - i > 1 ? (run === core ? null : known(run, depth)) : sentence(run, depth + 1);
        if (english !== null) break;
      }
      if (english === null) { done.push(spoken[i]); last = i + 1; } else { hit = true; done.push(english); }
      if (last < spoken.length) done.push(spoken[last]);
      i = last + 1;
    }
    if (hit) return wrap(done.join(''));
  }
  for (const separator of [/(\n+)/, /( – )/, /( → )/, /(: )/, /( \()(?=[^()]*\)$)/, /(; )/, /(, )/, /( \+ )/]) {
    const parts = core.split(separator);
    if (parts.length < 3) continue;
    let hit = false;
    const done = parts.map((part, i) => {
      if (i % 2) return part;
      const tail = separator.source.startsWith('( \\()') && part.endsWith(')') && i ? ')' : '';
      const english = sentence(tail ? part.slice(0, -1) : part, depth + 1);
      if (english !== null) hit = true;
      return (english ?? (tail ? part.slice(0, -1) : part)) + tail;
    });
    if (hit) return wrap(done.join(''));
  }
  const counted = /^([\d.,]+(?: ?[–/-] ?[\d.,]+)? )(\D.*)$/s.exec(core);
  if (counted) {
    const rest = sentence(counted[2], depth + 1);
    if (rest !== null) return wrap(counted[1] + rest);
  }
  return null;
}

/** Raw tool calls and results: keys and values, between quotes or in front of a colon. */
const data = (text) => text.replace(/"([^"]+)"|(?<=[({] ?|, )(\w+)(?=: )/g, (all, quoted, bare) => {
  const german = quoted ?? bare;
  const english = demo.data[german] ?? (german.length > 12 && / /.test(german) ? sentence(german) : null);
  return english === null ? all : all.replace(german, english);
});

const memo = new Map();
const missed = new Set();
export function toEnglish(text) {
  if (memo.has(text)) return memo.get(text);
  const found = /^\s*[({\[].*"/s.test(text) ? known(text.trim(), 0) ?? data(text) : sentence(text);
  const done = finish(found ?? text).replace(GERMAN_ONLY, '“$1”');
  memo.set(text, done);
  return done;
}

// --- in the page -------------------------------------------------------------------------------------------------
/* c8 ignore start */
function collect() {
  const texts = new Map();
  const seen = (rect) => rect.width > 0 && rect.bottom > 0 && rect.top < innerHeight && rect.right > 0 && rect.left < innerWidth;
  const add = (text, element) => {
    if (!/[A-Za-zÄÖÜäöüß0-9]/.test(text)) return;
    texts.set(text, texts.get(text) || seen(element.getBoundingClientRect()));
  };
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const parent = walker.currentNode.parentElement;
    if (parent && !/^(SCRIPT|STYLE)$/.test(parent.tagName) && !parent.closest('.ft-legend b, .ft-dl dd')?.textContent.match(/^\d\.\d{3}$/)) add(walker.currentNode.nodeValue, parent);
  }
  for (const field of document.querySelectorAll('input, textarea')) {
    if (field.placeholder) add(field.placeholder, field);
    if (field.value && (field.tagName === 'TEXTAREA' || /^(text|search|)$/.test(field.type))) add(field.value, field);
  }
  return [...texts];
}

function apply(entries) {
  const map = new Map(entries);
  // A countdown or a live curve goes on while the picture is taken: the same text with other numbers
  const shape = (text) => text.replace(/\d+/g, '0');
  const shapes = new Map(entries.filter(([german]) => /\d/.test(german) && /[A-Za-z%/]/.test(german)).map(([german, english]) => [shape(german), [german, english]]));
  const moved = (text) => {
    const [german, english] = shapes.get(shape(text)) || [];
    const before = english?.match(/\d+/g) || [];
    if (!german || before.join() !== german.match(/\d+/g).join()) return undefined;
    const now = text.match(/\d+/g);
    return english.replace(/\d+/g, () => now.shift());
  };
  const undo = [];
  const own = new Set();  // our own changes are seen by the observer too
  const asked = new Set();
  const change = (object, key) => {
    const german = object[key];
    if (own.has(german)) return;
    // A loss of 1.214 has a point in both languages, elsewhere this is one thousand two hundred and fourteen
    if (/^\d\.\d{3}$/.test(german) && object.parentElement?.closest('.ft-legend b, .ft-dl dd')) return;
    const english = map.get(german) ?? moved(String(german ?? ''));
    if (english === undefined && /[A-Za-z]/.test(german || '')) asked.add(german);
    if (english === undefined || english === german) return;
    own.add(english);
    object[key] = english;
    undo.push([object, key, german, object[key]]);
  };
  const visit = (root) => {
    if (root.nodeType === 3) { change(root, 'nodeValue'); return; }
    if (root.nodeType !== 1) return;
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) change(walker.currentNode, 'nodeValue');
    for (const field of [root, ...root.querySelectorAll('input, textarea')]) {
      if (!field.matches('input, textarea')) continue;
      if (field.placeholder) change(field, 'placeholder');
      if (field.value) change(field, 'value');
    }
  };
  visit(document.body);
  const lang = document.documentElement.lang;
  document.documentElement.lang = 'en';
  // The page keeps drawing (live curves, polls) while the picture is taken
  asked.clear();
  const watch = new MutationObserver(async (changes) => {
    for (const { type, target, addedNodes } of changes) (type === 'characterData' ? [target] : addedNodes).forEach(visit);
    if (!asked.size || !window.__aegisTranslate) return;
    const fresh = [...asked];
    asked.clear();
    for (const [german, english] of await window.__aegisTranslate(fresh)) map.set(german, english);
    if (window.__aegisGerman) visit(document.body);
    asked.clear();
  });
  // Answers of the server wait until the picture is taken, otherwise a poll draws the page anew in the middle of it
  const fetched = window.fetch;
  let release;
  const taken = new Promise((resolve) => { release = resolve; });
  window.fetch = async (...request) => { const answer = await fetched.apply(window, request); await taken; return answer; };
  watch.observe(document.body, { childList: true, characterData: true, subtree: true });
  window.__aegisGerman = () => {
    watch.disconnect();
    window.fetch = fetched;
    release();
    document.documentElement.lang = lang;
    for (const [object, key, german, english] of undo.reverse()) if (object[key] === english) object[key] = german;
    delete window.__aegisGerman;
  };
}
/* c8 ignore stop */

const listening = new WeakSet();
const busy = new WeakSet();

/** Runs `shoot` while `page` shows English texts. */
export async function inEnglish(page, shoot, name = '') {
  if (busy.has(page)) return shoot();  // Playwright takes a picture of an element through the page: English already
  busy.add(page);
  try { return await translated(page, shoot, name); } finally { busy.delete(page); }
}

/* c8 ignore start */
/** The knowledge net draws its names on a canvas: a change of the root's class makes it draw anew, here with other words. */
async function redraw(entries) {
  if (!document.querySelector('.nz-canvas')) return [];
  const pen = CanvasRenderingContext2D.prototype;
  const original = window.__aegisPen ||= { fillText: pen.fillText, strokeText: pen.strokeText };
  const map = new Map(entries || []);
  const seen = new Set();
  for (const method of ['fillText', 'strokeText']) {
    pen[method] = entries === null ? original[method] : function write(text, ...rest) { seen.add(text); return original[method].call(this, map.get(text) ?? text, ...rest); };
  }
  document.documentElement.classList.toggle('aegis-redraw');
  for (let i = 0; i < 4; i += 1) await new Promise(requestAnimationFrame);
  return [...seen];
}
/* c8 ignore stop */

async function translated(page, shoot, name) {
  if (!listening.has(page)) {
    listening.add(page);
    await page.exposeFunction('__aegisTranslate', (texts) => texts.map((text) => [text, toEnglish(text)])).catch(() => {});
  }
  const drawn = (await page.evaluate(redraw, [])).map((text) => [text, true]);
  const texts = [...await page.evaluate(collect), ...drawn];
  const here = Object.entries(demo.pages).find(([part]) => page.url().includes(part))?.[1] || {};
  await page.evaluate(apply, texts.map(([text]) => [text, here[text] ?? toEnglish(text)]));
  if (drawn.length) await page.evaluate(redraw, drawn.map(([text]) => [text, toEnglish(text)]));
  if (MISSING) {
    for (const [text, visible] of texts) {
      if (!visible || missed.has(text) || !LETTERS.test(text)) continue;
      missed.add(text);
      if (sentence(text) === null || /[äöüßÄÖÜ]|\b(und|oder|nicht|der|die|das|ist|mit|für|auf|ein|eine|von|zu|im|am)\b/.test(toEnglish(text))) {
        appendFileSync(MISSING, `${JSON.stringify([name, text, toEnglish(text)])}\n`);
      }
    }
  }
  try { return await shoot(); } finally {
    await page.evaluate(() => window.__aegisGerman?.()).catch(() => {});
    if (drawn.length) await page.evaluate(redraw, null).catch(() => {});
  }
}
