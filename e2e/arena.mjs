// UI test "Model arena" (roadmap T2): two local models answer the same question without names, the pick reveals them,
// moves the ranking and becomes a preference pair.
// Run:  node e2e/arena.mjs        (screenshots to docs/screenshots/1240-…1245-…)
import { run } from './lib-modelle.mjs';

await run({
  server: 'e2e/serve_modelle.py', port: 8971,
  flows: async ({ step, page, json, shot, phone, english, BASE, assert }) => {
    await step('Entry on the fine-tuning page leads to the arena', async () => {
      await page.goto(`${BASE}/#/feintuning`);
      await page.locator('.ar-entry', { hasText: 'Modell-Arena' }).click();
      await page.getByRole('heading', { name: 'Modell-Arena', level: 1 }).waitFor();
      assert.equal(await page.locator('.ar-setup .filter-chip.on').count(), 3);
    });

    await step('One round: answers side by side, no names anywhere', async () => {
      await page.locator('.ar-setup textarea').fill('Erkläre Skonto mit einem Beispiel.');
      await page.getByRole('button', { name: 'Runde starten' }).click();
      await page.locator('.ar-side .ar-pick').nth(1).waitFor({ timeout: 20000 });
      const text = await page.locator('.ar-round').innerText();
      assert.match(text, /Antwort A[\s\S]*Antwort B/);
      assert.doesNotMatch(text, /qwen|llama|aegis:/i);
      await shot('1240-arena-blind-test', page.locator('.ar-round'), 'end');
    });

    await step('The pick reveals the names, saves a pair and fills the ranking', async () => {
      await page.getByRole('button', { name: 'A ist besser' }).click();
      await page.locator('.ar-side.won').waitFor();
      assert.match(await page.locator('.ar-result').innerText(), /gewinnt\. Als Trainingspaar gespeichert/);
      assert.equal(await page.locator('.ar-ranking li').count(), 2);
    });

    await step('Taking the pick back opens the round again', async () => {
      await page.getByRole('button', { name: 'Wahl zurücknehmen' }).click();
      await page.locator('.ar-pick').first().waitFor();
      assert.equal(await page.locator('.ar-ranking li').count(), 0);
      assert.equal((await json('/finetune/arena')).pairs, 0);
      await page.getByRole('button', { name: 'Beide schlecht' }).click();
      const sheet = page.locator('.modal.ar-sheet');
      await sheet.locator('textarea').fill('Skonto ist ein Preisnachlass für schnelles Bezahlen.');
      await sheet.getByRole('button', { name: 'Speichern' }).click();
      await page.locator('.ar-result', { hasText: 'Beide schlecht. Als Trainingspaar gespeichert.' }).waitFor();
    });

    await step('Several rounds: the good model leads', async () => {
      const models = (await json('/finetune/arena')).models.map((m) => m.name);
      for (let i = 0; i < 9; i += 1) {
        let duel = await json('/finetune/arena', { models, question: i % 2 ? 'Wie viele Urlaubstage habe ich?' : 'Was ist Skonto?' });
        while (duel.status === 'laeuft') { await page.waitForTimeout(200); duel = await json(`/finetune/arena/${duel.id}`); }
        const score = (text) => (/980|Resturlaub/.test(text) ? 2 : /Rabatt|30 Tage\.$/.test(text) ? 1 : 0);
        await json(`/finetune/arena/${duel.id}/pick`, { pick: score(duel.answer_a) > score(duel.answer_b) ? 'a' : 'b' });
      }
      await page.reload();
      await page.locator('.ar-ranking li').nth(2).waitFor();
      assert.match(await page.locator('.ar-ranking li').first().innerText(), /aegis:v2/);
      await shot('1241-arena-ranking', page.locator('.ar-ranking'), 'center');
    });

    await step('The pairs are in the sensitive dataset, marked as arena', async () => {
      const { datasets } = await json('/finetune/arena');
      const set = datasets.find((d) => d.name === 'Aus der Modell-Arena');
      await page.goto(`${BASE}/#/feintuning/daten/${set.id}`);
      await page.getByRole('button', { name: 'Modell-Arena', exact: true }).click();
      await page.getByText('Preisnachlass').first().waitFor();
      assert.equal((await json(`/finetune/datasets/${set.id}`)).sensitive, true);
    });

    await step('Questions from a dataset with test questions', async () => {
      const preset = (await json('/finetune/meta')).dataset_presets[0];
      const set = await json(`/finetune/presets/${preset.key}`, {});
      await page.goto(`${BASE}/#/feintuning/arena?daten=${set.id}`);
      await page.getByRole('radio', { name: 'Testfragen' }).click();
      assert.match(await page.locator('.ar-setup').innerText(), /kommt nie ins Training/);
    });

    await step('In English', async () => {
      await page.goto(`${BASE}/#/feintuning/arena`);
      await english(async () => {
        await page.getByRole('heading', { name: 'Model arena', level: 1 }).waitFor();
        assert.match(await page.locator('.ar-setup').innerText(), /Start a round|Next round/);
      });
    });

    await step('iPhone: answers below each other, light', async () => {
      await phone('light', async (p) => {
        await p.goto(`${BASE}/#/feintuning/arena`);
        await p.locator('.ar-setup textarea').fill('Wie viele Urlaubstage habe ich?');
        await p.getByRole('button', { name: 'Runde starten' }).click();
        await p.locator('.ar-pick').nth(1).waitFor({ timeout: 20000 });
        await shot('1242-phone-arena', p.locator('.ar-round'), 'start', p);
      });
    });
  },
});
