// Interface test "continue exactly after a crash" (roadmap T5): the training is killed hard on the PC, Ægis continues it
// by itself from the exact checkpoint and says so. Screenshots 1283–1284.
//   node e2e/feintuning-weiter.mjs
import { run } from './training-helfer.mjs';

await run({
  title: 'Ægis fine-tuning: continue exactly', port: 8971, rigPort: 11471,
  tests: async (t) => {
    const { page, assert, call } = t;
    let id;
    await t.step('crash: the training goes on from its checkpoint by itself', async () => {
      await call('POST', '/e2e/rechner', { train_delay: 0.25 });
      id = (await call('POST', '/finetune/jobs', { dataset_id: t.dataset, base_model: 'llama3.2-3b', preset: 'ausgewogen', name: 'IT-Sicherheit', device: t.rig })).id;
      await t.until(id, (j) => (j.progress?.checkpoint || 0) >= 40);
      await call('POST', '/e2e/rechner', { crash: true });
      const job = await t.until(id, (j) => j.status === 'laeuft' && j.progress?.resumed && j.progress.iteration > j.progress.resumed.iteration + 20);
      assert.equal(job.progress.resumed.exact, true);
      await page.goto(`${t.BASE}/#/feintuning/training/${id}`);
      const note = page.locator('.ft-restarts');
      await note.waitFor({ timeout: 15000 });
      assert.match(await note.innerText(), /abgestürzt[\s\S]*genau dort weiter[\s\S]*Optimierer/);
      await page.waitForTimeout(600);
      await t.shot('1283-training-continued-exactly');
    });
    await t.step('iPhone: the same note', async () => {
      await t.phone(`#/feintuning/training/${id}`, '1284-handy-genau-fortgesetzt', async (m) => {
        await m.locator('.ft-restarts').waitFor({ timeout: 20000 });
        await m.locator('.ft-restarts').evaluate((el) => el.scrollIntoView({ block: 'center' }));
      });
    });
    await t.step('finished', async () => {
      await call('POST', '/e2e/rechner', { train_delay: 0.001 });
      const job = await t.until(id, (j) => j.status === 'fertig', 400);
      assert.equal(job.progress.iteration, job.progress.iters);
    });
  },
});
