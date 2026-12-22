// Interface test "overnight queue" (roadmap T17): plan a training for the night, order, cooling break, pause, report, iPhone.
// Screenshots 1309–1312.
//   node e2e/feintuning-nacht.mjs
import { run } from './training-helfer.mjs';

const clock = (shift) => new Date(Date.now() + shift * 3600e3).toTimeString().slice(0, 5);

await run({
  title: 'Ægis fine-tuning: overnight queue', port: 8996, rigPort: 11496, env: { AEGIS_FAKE_MLX_DELAY: '0.004', AEGIS_FAKE_HOT: '2' },
  tests: async (t) => {
    const { page, assert, call } = t;
    const ids = [];
    let set;
    const plan = async (name, more = {}) => (await call('POST', '/finetune/jobs', { dataset_id: set.id, base_model: 'llama3.2-1b', preset: 'schnell', name, night: true, device: t.rig, ...more })).id;
    await t.step('a training goes into the night plan', async () => {
      set = await call('POST', '/finetune/datasets', { name: 'Kundendienst', kind: 'frei', system_prompt: 'Du hilfst im Kundendienst.' });
      await call('POST', `/finetune/datasets/${set.id}/examples`, { items: Array.from({ length: 60 }, (_, i) => ({ prompt: `Was tun bei Fehler ${i + 1}?`, response: `Bei Fehler ${i + 1} zuerst Ventil ${(i % 7) + 1} schließen und den Vorgang melden.` })) });
      await call('PUT', '/settings', { finetune_night_start: clock(3), finetune_night_end: clock(11) });
      await page.goto(`${t.BASE}/#/feintuning/training/neu?daten=${set.id}&rechner=${encodeURIComponent(t.rig)}&wann=nacht`);
      await page.locator('.ft-schedule').getByText(/Kommt in die Warteschlange für die Nacht/).waitFor({ timeout: 20000 });
      await page.locator('.ft-summary .ft-big').waitFor();
      await page.getByRole('button', { name: 'Training planen' }).click();
      await page.waitForURL(/feintuning\/training\/[0-9a-f]+$/, { timeout: 15000 });
      ids.push(page.url().split('/').pop());
      await page.locator('.ft-wait', { hasText: 'wartet auf die Nacht' }).waitFor({ timeout: 15000 });
      await page.getByRole('button', { name: 'Sofort starten' }).waitFor();
    });
    await t.step('order and forecast', async () => {
      for (const [name, minutes] of [['Kundendienst gründlich', 330], ['Kundendienst kurz', 90]]) ids.push(await plan(name, { overrides: { minutes } }));
      await page.goto(`${t.BASE}/#/feintuning`);
      await page.getByRole('link', { name: 'Nachtplan: 3' }).click();
      await page.locator('.nt-row').nth(2).waitFor({ timeout: 15000 });
      await page.getByRole('button', { name: 'Kundendienst kurz früher' }).click();
      await page.locator('.nt-row').nth(1).getByText('Kundendienst kurz').waitFor({ timeout: 15000 });
      const plan2 = await call('GET', '/finetune/night');
      assert.deepEqual(plan2.queue.map((e) => e.id), [ids[0], ids[2], ids[1]]);
      assert.equal(await page.locator('.nt-bar').count(), 3);
      const bars = await page.locator('.nt-bar').evaluateAll((all) => all.map((b) => b.getBoundingClientRect()).map((r) => [r.left, r.right]));
      assert.ok(bars.every(([left], i) => !i || left >= bars[i - 1][1] - 1), 'bars overlap');
      await t.shot('1309-night-plan');
    });
    await t.step('the night begins, the card gets hot', async () => {
      await call('POST', '/e2e/rechner', { train_delay: 0.08 });
      await call('PUT', '/settings', { finetune_night_start: clock(-1), finetune_night_end: clock(7) });
      const job = await t.until(ids[0], (j) => !!j.progress.cooling, 300);
      assert.ok(job.progress.cooling.value >= 79);
      await page.goto(`${t.BASE}/#/feintuning/training/${ids[0]}`);
      await page.locator('.callout', { hasText: 'Das Training ruht kurz' }).waitFor({ timeout: 6000 });
      await t.shot('1310-nachtplan-pause-hitze');
    });
    await t.step('one after the other, then the morning report', async () => {
      await call('POST', '/e2e/rechner', { train_delay: 0.001 });
      await t.until(ids[0], (j) => j.status === 'fertig', 600);
      await t.until(ids[2], (j) => j.status === 'laeuft', 200);
      await call('PUT', '/settings', { finetune_night_start: clock(-2), finetune_night_end: clock(1 / 60) });  // the night ends with this minute
      await t.until(ids[2], (j) => j.status === 'fertig', 600);
      await page.goto(`${t.BASE}/#/feintuning/nacht`);
      await page.locator('.nt-report').first().waitFor({ timeout: 110000 });
      assert.match(await page.locator('.nt-report').first().innerText(), /2 von 3 Trainings fertig[\s\S]*Abkühlpausen[\s\S]*kam noch nicht dran/);
      await page.locator('.nt-report').first().scrollIntoViewIfNeeded();
      await t.shot('1311-night-report');
    });
    await t.step('iPhone', async () => {
      await t.phone('#/feintuning/nacht', '1312-handy-nachtplan', async (m) => {
        await m.locator('.nt-row').first().waitFor({ timeout: 20000 });
        assert.ok(await m.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
      });
    });
  },
});
