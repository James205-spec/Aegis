// Interface test "more preference methods" (roadmap T8): KTO from plain thumbs, ORPO without a training before it, iPhone.
// Screenshots 1294–1296.
//   node e2e/feintuning-praeferenz.mjs
import { run } from './training-helfer.mjs';

await run({
  title: 'Ægis fine-tuning: preferences', port: 8989, rigPort: 11489, env: {},
  tests: async (t) => {
    const { page, assert, call } = t;
    let dataset, id;
    await call('POST', '/e2e/rechner', { train_delay: 0.001 });
    await t.step('thumbs down without a better answer lead to the KTO tip', async () => {
      dataset = (await call('POST', '/e2e/rechner', { thumbs: { gut: 24, schlecht: 9 } })).dataset;
      const first = await call('POST', '/finetune/jobs', { dataset_id: dataset, base_model: 'llama3.2-3b', name: 'Nordlicht-Assistent', device: t.rig, overrides: { iters: 60 } });
      const job = await t.until(first.id, (j) => j.status === 'fertig', 400);
      assert.ok(job.advice.tips.some((tip) => tip.action?.overrides?.objective === 'kto'));
      await page.goto(`${t.BASE}/#/feintuning/training/${first.id}`);
      const button = page.getByRole('button', { name: 'Aus den Daumen lernen' });
      await button.waitFor({ timeout: 20000 });
      await button.evaluate((el) => el.scrollIntoView({ block: 'center' }));
      await t.shot('1294-daumen-tipp');
      await button.click();
      await page.getByRole('button', { name: 'Starten', exact: true }).click();
      await page.waitForFunction((old) => location.hash.includes('/training/') && !location.hash.includes(old), first.id, { timeout: 15000 });
      id = (await page.evaluate(() => location.hash)).split('/').pop();
    });
    await t.step('KTO: good and bad answers, share in the right direction', async () => {
      const job = await t.until(id, (j) => j.status === 'fertig', 400);
      assert.equal(job.result.technik.objective, 'kto');
      assert.equal(job.result.technik.pair_kinds.daumen_runter, 9);
      const panel = page.locator('.ft-dpo');
      await panel.waitFor({ timeout: 15000 });
      assert.match(await panel.innerText(), /KTO[\s\S]*Stärke 0,1[\s\S]*Daumen runter/);
      await panel.evaluate((el) => el.scrollIntoView({ block: 'center' }));
      await t.shot('1295-kto-result');
    });
    await t.step('ORPO: chosen in expert mode, without a training before it', async () => {
      await page.goto(`${t.BASE}/#/feintuning/training/neu?daten=${t.dataset}&rechner=${encodeURIComponent(t.rig)}`);
      const expert = page.locator('details', { hasText: 'Expertenmodus' }).first();
      await expert.locator('summary').first().click();
      await page.locator('label.field', { hasText: 'Trainingsziel' }).locator('select').selectOption('orpo');
      await page.locator('.ft-note-line', { hasText: 'ORPO' }).waitFor({ timeout: 15000 });
      const made = await call('POST', '/finetune/jobs', { dataset_id: t.dataset, base_model: 'qwen3-8b', name: 'ORPO', device: t.rig, overrides: { objective: 'orpo', iters: 60 } });
      const job = await t.until(made.id, (j) => j.status === 'fertig', 400);
      assert.equal(job.result.technik.objective, 'orpo');
    });
    await t.step('iPhone', async () => {
      await t.phone(`#/feintuning/training/${id}`, '1296-handy-kto', async (m) => {
        const panel = m.locator('.ft-dpo');
        await panel.waitFor({ timeout: 20000 });
        await panel.evaluate((el) => el.scrollIntoView({ block: 'center' }));
        assert.equal((await m.locator('.appbar-back').innerText()).trim(), 'Zurück');
      });
    });
  },
});
