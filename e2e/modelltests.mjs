// UI test "Model tests" (roadmap T4): the fixed tool-calling benchmark for every local model, the detail page, and the
// same questions before/after a training.
// Run:  node e2e/modelltests.mjs        (screenshots to docs/screenshots/1243-…1246-…)
import { run } from './lib-modelle.mjs';

await run({
  server: 'e2e/serve_modelle.py', port: 8972, env: { AEGIS_CHAT_DELAY: '0.2' },
  flows: async ({ step, page, json, shot, phone, english, BASE, assert }) => {
    await step('Test all models: progress, then a ranking', async () => {
      await page.goto(`${BASE}/#/feintuning`);
      await page.locator('.ar-entry', { hasText: 'Modelltests' }).click();
      await page.getByRole('heading', { name: 'Modelltests', level: 1 }).waitFor();
      await page.getByRole('button', { name: 'Test starten' }).click();
      await page.getByText(/von 24 Fragen/).first().waitFor({ timeout: 10000 });
      await page.waitForFunction(() => document.querySelectorAll('.mt-ranking a.mt-row').length === 3, null, { timeout: 60000 });
      const { tests } = await json('/finetune/tests');
      const score = Object.fromEntries(tests.map((x) => [x.model, x.score]));
      assert.ok(score['aegis:v2'] > score['llama3.2:3b'] && score['llama3.2:3b'] > score['qwen3:8b'], JSON.stringify(score));
      assert.match(await page.locator('.mt-ranking a.mt-row').first().innerText(), /aegis:v2/);
      await shot('1243-model-tests-tools');
    });

    await step('Detail page: every question with expected call and answer', async () => {
      await page.locator('.mt-ranking a.mt-row', { hasText: 'Llama' }).click();
      await page.locator('.mt-cases li').nth(23).waitFor();
      assert.match(await page.locator('.mt-cases li.warn').first().innerText(), /Angaben weichen ab/);
      await shot('1244-modelltest-fragen');
      await english(async () => {
        await page.getByText('Questions and answers').waitFor();
      });
    });

    await step('iPhone, light: the ranking fits', async () => {
      await phone('light', async (p) => {
        await p.goto(`${BASE}/#/feintuning/tests`);
        await p.locator('.mt-ranking a.mt-row').nth(2).waitFor();
        await shot('1245-handy-modelltests', p.locator('.mt-ranking'), 'center', p);
      });
    });
  },
});

await run({
  server: 'e2e/serve_finetune.py', port: 8973,
  flows: async ({ step, page, json, shot, api, BASE, assert }) => {
    await step('Training page: tool test before and after', async () => {
      const set = await json('/finetune/presets/deutsch-werkzeuge', {});
      await api.post(`${BASE}/e2e/finetune`, { data: { delay: '0.01' } });
      let job = await json('/finetune/jobs', { dataset_id: set.id, base_model: 'llama3.2-3b', name: 'Deutsch und Werkzeuge', overrides: { iters: 100 } });
      for (let i = 0; i < 400 && ['wartet', 'laeuft'].includes(job.status); i += 1) { await page.waitForTimeout(200); job = await json(`/finetune/jobs/${job.id}`); }
      assert.equal(job.status, 'fertig', job.error);
      assert.equal(job.result.tool_bench.count, 12);
      assert.equal(job.result.tool_eval.count, 6, 'the dataset\'s own cases stay as they were');
      assert.ok(job.result.tool_bench.after > job.result.tool_bench.before);
      await page.goto(`${BASE}/#/feintuning/training/${job.id}`);
      const panel = page.locator('.mt-panel', { hasText: 'Werkzeug-Test' });
      await panel.waitFor();
      await panel.locator('summary').click();
      await shot('1246-training-tool-test', panel, 'start');
      await page.goto(`${BASE}/#/feintuning/vergleich?ids=${job.id}`);
      await page.locator('.ft-variant dt', { hasText: 'Werkzeug-Test' }).waitFor();
    });
  },
});
