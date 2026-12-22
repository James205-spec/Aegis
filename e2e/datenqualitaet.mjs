// UI test "Data quality" (roadmap T10): near-duplicates, a test question in the training, wrong language, format errors and
// length outliers show up in the quality box; one click cleans up.
// Run:  node e2e/datenqualitaet.mjs        (screenshots to docs/screenshots/1247-…1248-…)
import { run } from './lib-modelle.mjs';

const LONG = 'Reisekosten reichen Sie bitte innerhalb von sechs Monaten nach der Reise mit allen Belegen im Portal ein.';
await run({
  server: 'e2e/serve_modelle.py', port: 8974,
  flows: async ({ step, page, json, shot, phone, BASE, assert }) => {
    let set;
    await step('A dataset with every kind of flaw', async () => {
      const preset = await json('/finetune/presets/it-sicherheit', {});
      set = await json(`/finetune/datasets/${preset.id}`);
      const add = (prompt, response, split = '') => json(`/finetune/datasets/${set.id}/examples`, { items: [{ prompt, response, split }] });
      await add('Bis wann muss ich meine Reisekosten einreichen?', LONG);
      await add('Bis wann muss ich meine Reisekosten einreichen? Danke', LONG.replace('bitte ', ''));
      const { items } = await json(`/finetune/datasets/${set.id}/examples?filter=test&limit=5`);
      await add(`${items[0].prompt} Bitte`, items[0].response);
      await add('Wie melde ich mich krank und wer muss es wissen?', 'You should call your manager and tell them that you are ill.');
      await add('Wie beantworte ich eine Beschwerde?', 'Sehr geehrte Frau [Name], vielen Dank für Ihre Nachricht.');
      await add('Erklär mir unser Lager ganz genau.', 'Das Lager hat drei Hallen und jede Halle hat ihre eigene Aufgabe. '.repeat(60));
    });

    await step('The quality box names them, the usual ones are ticked', async () => {
      await page.goto(`${BASE}/#/feintuning/daten/${set.id}`);
      const box = page.locator('.ft-quality');
      await box.waitFor();
      const text = await box.innerText();
      for (const label of ['Fast identische Beispiele', 'Testfrage steckt im Training', 'Falsche Sprache', 'Formatfehler', 'Auffällig lange Antworten']) assert.ok(text.includes(label), `${label} missing:\n${text}`);
      const ticked = async (label) => box.locator('.ft-issue', { hasText: label }).locator('input').isChecked();
      assert.equal(await ticked('Testfrage steckt im Training'), true);
      assert.equal(await ticked('Falsche Sprache'), false);
      await shot('1247-data-quality', box, 'center');
    });

    await step('Tapping a finding shows the examples with the reason', async () => {
      await page.locator('.ft-issue', { hasText: 'Testfrage steckt im Training' }).getByRole('button').click();
      await page.locator('.ft-issue-tag', { hasText: 'fast gleich wie die Testfrage' }).waitFor();
      assert.equal(await page.locator('.ft-example').count(), 1);
    });

    await step('One click cleans up; the example is blocked, not gone', async () => {
      const before = (await json(`/finetune/datasets/${set.id}`)).examples;
      const score = (await json(`/finetune/datasets/${set.id}/quality`)).score;
      await page.locator('.ft-quality').getByRole('button', { name: 'Bereinigen' }).click();
      await page.locator('.toast', { hasText: 'Bereinigt' }).waitFor();
      await page.waitForFunction(() => !/Testfrage steckt|Formatfehler|Fast identische/.test(document.querySelector('.ft-quality').innerText));
      assert.equal((await json(`/finetune/datasets/${set.id}`)).examples, before);
      assert.ok((await json(`/finetune/datasets/${set.id}/quality`)).score > score);
    });

    await step('iPhone, light', async () => {
      await phone('light', async (p) => {
        await p.goto(`${BASE}/#/feintuning/daten/${set.id}`);
        await p.locator('.ft-quality').waitFor();
        await shot('1248-handy-datenqualitaet', p.locator('.ft-quality'), 'center', p);
      });
    });
  },
});
