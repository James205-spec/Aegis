// Runs only the UI flows that a change touches, several at a time (Q1, nightly list).
//   node e2e/changed.mjs                      changes against origin/main plus everything not committed yet
//   node e2e/changed.mjs --base HEAD~1        changes since a certain state
//   node e2e/changed.mjs --files a.py b.js    as if exactly these files had changed
//   node e2e/changed.mjs --all                every flow
//   node e2e/changed.mjs --flows team,run:osint
//   options: --list (only say what would run) · --jobs 3 · --screenshots (write docs/screenshots at full size)
// Which flow checks which file is in e2e/flows.json. One flow with screenshots: node e2e/<flow>.mjs as before.
import { execFileSync, spawn } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, writeFileSync } from 'node:fs';
import { availableParallelism, tmpdir } from 'node:os';
import { basename, dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, '..');
const MAP = JSON.parse(readFileSync(join(HERE, 'flows.json'), 'utf8'));
const FLOW_TIMEOUT = 15 * 60_000;
const FIRST_PORT = 9200 + (process.pid % 40) * 120;  // two runs at the same time (two worktrees) stay out of each other's way

const args = process.argv.slice(2);
const flag = (name) => args.includes(`--${name}`);
const value = (name, fallback = '') => { const i = args.indexOf(`--${name}`); return i >= 0 ? args[i + 1] ?? '' : fallback; };
const git = (...command) => execFileSync('git', command, { cwd: ROOT, encoding: 'utf8' }).split('\n').filter(Boolean);

const toRegExp = (glob) => new RegExp(`^${glob.split(/(\*\*|\*)/).map((bit) => (
  bit === '**' ? '.*' : bit === '*' ? '[^/]*' : bit.replace(/[.+?^${}()|[\]\\]/g, '\\$&'))).join('')}$`);
const matches = (file, globs) => globs.some((glob) => toRegExp(glob).test(file));

const areas = Object.values(MAP.areas);
const listed = [...MAP.core.flows, ...areas.flatMap((area) => area.flows)];
// A flow nobody has added to flows.json yet still counts: it runs with --all and when its own files change
const unlisted = readdirSync(HERE).filter((name) => name.endsWith('.mjs') && !/^(record_|make_|lib-|changed|preload)/.test(name))
  .map((name) => name.slice(0, -4)).filter((name) => !listed.some((flow) => flow.split(':')[0] === name));
const everyFlow = [...new Set([...listed, ...unlisted])];
const script = (flow) => `e2e/${flow.split(':')[0]}.mjs`;

// The script itself, its test server and the fixtures they import: followed through the files of e2e/ and tests/
function ownFiles(flow, seen = new Set()) {
  const visit = (file) => {
    if (seen.has(file) || !existsSync(join(ROOT, file))) return;
    seen.add(file);
    const text = readFileSync(join(ROOT, file), 'utf8');
    for (const [, name] of text.matchAll(/\b([a-z0-9_-]+\.(?:py|mjs))\b/gi)) visit(`e2e/${name}`);
    for (const [, names] of text.matchAll(/from tests import ([^\n;]+)/g)) for (const name of names.split(',')) visit(`tests/${name.trim().split(/\s/)[0]}.py`);
    for (const [, name] of text.matchAll(/(?:from|import) tests\.([a-z0-9_]+)/gi)) visit(`tests/${name}.py`);
  };
  visit(script(flow));
  return seen;
}

function changedFiles() {
  const from = args.indexOf('--files');
  if (from >= 0) return args.slice(from + 1).filter((name) => !name.startsWith('--'));
  const base = value('base', 'origin/main');
  const start = git('merge-base', base, 'HEAD')[0];
  return [...new Set([...git('-c', 'core.quotePath=false', 'diff', '--name-only', start), ...git('ls-files', '--others', '--exclude-standard')])];
}

function select() {
  if (flag('all')) return { flows: everyFlow, why: 'all flows' };
  if (value('flows')) {
    const flows = value('flows').split(',').map((name) => name.trim()).filter(Boolean);
    const unknown = flows.filter((name) => !everyFlow.includes(name));
    if (unknown.length) throw new Error(`Unknown flows: ${unknown.join(', ')}`);
    return { flows, why: 'chosen by hand' };
  }
  const files = changedFiles();
  const flows = new Set();
  // The version number changes with every push and alone says nothing about the interface
  const meaningful = files.filter((file) => file !== 'aegis/__init__.py');
  for (const file of meaningful) {
    const touched = areas.filter((area) => matches(file, area.files));
    touched.forEach((area) => area.flows.forEach((flow) => flows.add(flow)));
    const unknown = file.startsWith('aegis/') && !touched.length && !matches(file, MAP.core.files);
    if (unknown) console.log(`Not in e2e/flows.json, so the core flows run: ${file}`);
    if (unknown || matches(file, MAP.core.files)) MAP.core.flows.forEach((flow) => flows.add(flow));
  }
  const support = new Set(meaningful.filter((file) => /^(e2e|tests)\//.test(file)));
  if (support.size) for (const flow of everyFlow) if ([...ownFiles(flow)].some((file) => support.has(file) && file !== 'e2e/changed.mjs')) flows.add(flow);
  return { flows: everyFlow.filter((flow) => flows.has(flow)), why: `${files.length} changed files` };
}

const children = new Set();

function run(flow, slot, shots) {
  const [name, partName] = flow.split(':');
  const started = Date.now();
  return new Promise((done) => {
    const child = spawn(process.execPath, ['--import', pathToFileURL(join(HERE, 'preload.mjs')).href, join(HERE, `${name}.mjs`)], {
      cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'], detached: true, // own group, so a hanging flow takes its servers with it
      env: {
        ...process.env, AEGIS_E2E_PORT: String(FIRST_PORT + slot * 20), ...(partName ? { AEGIS_E2E_PARTS: partName } : {}),
        ...(flag('screenshots') ? {} : { AEGIS_E2E_SHOTS: join(shots, flow.replace(':', '-')), AEGIS_E2E_SCALE: MAP.sharp.includes(name) ? '' : process.env.AEGIS_E2E_SCALE || '1' }),
      },
    });
    children.add(child);
    let output = '';
    child.stdout.on('data', (data) => { output += data; });
    child.stderr.on('data', (data) => { output += data; });
    const stopGroup = () => { try { process.kill(-child.pid, 'SIGKILL'); } catch { /* already gone */ } };
    const timer = setTimeout(() => { output += `\nStopped after ${FLOW_TIMEOUT / 60_000} minutes.`; stopGroup(); }, FLOW_TIMEOUT);
    child.on('close', (code) => {
      clearTimeout(timer);
      children.delete(child);
      stopGroup();
      writeFileSync(join(shots, `${flow.replace(':', '-')}.log`), output);
      done({ flow, ok: code === 0, seconds: Math.round((Date.now() - started) / 1000), output });
    });
  });
}

async function main() {
  const { flows, why } = select();
  console.log(`${flows.length} of ${everyFlow.length} UI flows (${why})${flows.length ? `: ${flows.join(', ')}` : ''}`);
  if (flag('list') || !flows.length) return;
  const jobs = Math.max(1, Number(value('jobs')) || Math.min(4, availableParallelism()));
  const shots = process.env.AEGIS_E2E_OUTPUT || mkdtempSync(join(tmpdir(), 'aegis-e2e-check-'));
  mkdirSync(shots, { recursive: true });
  const waiting = [...flows];
  const results = [];
  const started = Date.now();
  const worker = async (slot) => {
    while (waiting.length) {
      const flow = waiting.shift();
      let result = await run(flow, slot, shots);
      if (!result.ok) { // side by side a timing can slip: a failure only counts when it fails again
        console.log(`  … ${flow} failed after ${result.seconds} s, trying once more`);
        const first = result;
        result = await run(flow, slot, shots);
        result.repeated = true;
        if (!result.ok) result.output = `${first.output}\n--- second try ---\n${result.output}`;
      }
      results.push(result);
      console.log(`  ${result.ok ? '✓' : '✗'} ${flow} (${result.seconds} s${result.repeated && result.ok ? ', second try' : ''})`);
      if (!result.ok) console.log(result.output.split('\n').slice(-60).join('\n').replace(/^/gm, '      '));
    }
  };
  await Promise.all(Array.from({ length: Math.min(jobs, waiting.length) }, (_, slot) => worker(slot)));
  const failed = results.filter((result) => !result.ok).map((result) => result.flow);
  console.log(`\n${results.length - failed.length} of ${results.length} flows passed in ${Math.round((Date.now() - started) / 1000)} s. Logs and images: ${shots}`);
  if (failed.length) { console.log(`Failed: ${failed.join(', ')}`); process.exitCode = 1; }
}

for (const signal of ['SIGINT', 'SIGTERM']) process.on(signal, () => {
  for (const child of children) { try { process.kill(-child.pid, 'SIGKILL'); } catch { /* already gone */ } }
  process.exit(130);
});

if (process.argv[1] && basename(process.argv[1]) === 'changed.mjs') {
  main().catch((error) => { console.error(error.message); process.exitCode = 1; });
}
