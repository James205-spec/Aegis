// Interface test "training with rewards" (GRPO, roadmap T9): template with checkable tasks, plan, live attempts, result, iPhone.
// Screenshots 1297–1300.
//   node e2e/feintuning-belohnung.mjs
import { run } from './training-helfer.mjs';

await run({
  title: 'Ægis fine-tuning: rewards', port: 8990, rigPort: 11490, env: {},
  tests: async (t) => {
    const { page, assert, call } = t;
    let dataset, id;
    await t.step('template with checkable tasks', async () => {
      const made = await call('POST', '/finetune/presets/pruefbare-aufgaben', { name: 'Prüfbare Aufgaben', size: 'kompakt' });
      dataset = made.id || made.dataset?.id;
      await page.goto(`${t.BASE}/#/feintuning/daten/${dataset}`);
      await page.getByRole('heading', { level: 1, name: 'Prüfbare Aufgaben' }).waitFor({ timeout: 20000 });
    });
    await t.step('expert mode: goal GRPO, plan names the tasks; large models are refused', async () => {
      await page.goto(`${t.BASE}/#/feintuning/training/neu?daten=${dataset}&rechner=${encodeURIComponent(t.rig)}&modell=qwen3-4b`);
      const expert = page.locator('details', { hasText: 'Expertenmodus' }).first();
      await expert.locator('summary').first().click();
      await page.locator('label.field', { hasText: 'Trainingsziel' }).locator('select').selectOption('grpo');
      const note = page.locator('.ft-note-line', { hasText: 'Belohnungstraining (GRPO)' });
      const small = page.locator('.ft-model', { hasText: 'Qwen3 4B' }).first();
      if (!await note.isVisible().catch(() => false) && await small.count()) await small.click();
      await note.waitFor({ timeout: 15000 });
      assert.match(await note.innerText(), /prüfbaren Aufgaben[\s\S]*6-mal/);
      await note.evaluate((el) => el.scrollIntoView({ block: 'center' }));
      await t.shot('1297-belohnung-plan');
      const refused = await page.evaluate(async (body) => { const r = await fetch('/api/finetune/plan', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) }); return [r.status, await r.text()]; },
        { dataset_id: dataset, base_model: 'qwen3-8b', device: t.rig, overrides: { objective: 'grpo' } });
      assert.match(refused[1], /nur mit kleinen Modellen/);
    });
    await t.step('live: points, attempts of the task it learns most from', async () => {
      await call('POST', '/e2e/rechner', { train_delay: 0.35 });
      id = (await call('POST', '/finetune/jobs', { dataset_id: dataset, base_model: 'qwen3-4b', name: 'Rechen-Assistent', device: t.rig, overrides: { objective: 'grpo', iters: 200 } })).id;
      await page.goto(`${t.BASE}/#/feintuning/training/${id}`);
      const panel = page.locator('.ft-reward');
      await panel.locator('.ft-reward-example').waitFor({ timeout: 40000 });
      assert.match(await panel.innerText(), /Rechnen[\s\S]*Daran lernt es gerade[\s\S]*Bester Versuch[\s\S]*Schwächster Versuch/i);
      await panel.evaluate((el) => el.scrollIntoView({ block: 'center' }));
      await t.shot('1298-reward-live');
      await call('POST', '/e2e/rechner', { train_delay: 0.001 });
    });
    await t.step('result', async () => {
      const job = await t.until(id, (j) => j.status === 'fertig', 400);
      assert.equal(job.result.technik.objective, 'grpo');
      assert.ok(job.progress.rewards.useful > 0);
      await page.locator('.ft-live-ring', { hasText: '100' }).waitFor({ timeout: 20000 });
      await page.evaluate(() => document.getElementById('main').scrollTo(0, 0));
      await t.shot('1299-belohnung-ergebnis');
    });
    await t.step('iPhone', async () => {
      await t.phone(`#/feintuning/training/${id}`, '1300-handy-belohnung', async (m) => {
        const panel = m.locator('.ft-reward');
        await panel.waitFor({ timeout: 20000 });
        await panel.evaluate((el) => el.scrollIntoView({ block: 'start' }));
      });
    });
  },
});
