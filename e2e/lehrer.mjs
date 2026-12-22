// UI test "Teacher model" (roadmap T6): a local model writes new examples for a sensitive dataset, the filter sorts out, the
// report shows how it went; a cloud model is not offered for sensitive data.
// Run:  node e2e/lehrer.mjs        (screenshots to docs/screenshots/1249-…1252-…)
import { run } from './lib-modelle.mjs';

await run({
  server: 'e2e/serve_modelle.py', port: 8975, env: { AEGIS_CHAT_DELAY: '1.2' },
  flows: async ({ step, page, json, shot, phone, english, BASE, assert }) => {
    let set;
    await step('Sensitive dataset: only local models are offered', async () => {
      set = await json('/finetune/presets/it-sicherheit', {});
      await json(`/finetune/datasets/${set.id}`, { sensitive: true }, 'patch');
      await page.goto(`${BASE}/#/feintuning/daten/${set.id}`);
      await page.locator('.ft-tool', { hasText: 'Lehrer-Modell' }).click();
      const sheet = page.locator('.ft-modal');
      await sheet.waitFor();
      const options = await sheet.locator('select option').allInnerTexts();
      assert.ok(options.length >= 3 && options.every((o) => o.startsWith('Lokal:')), options.join(', '));
      assert.ok((await sheet.innerText()).includes('Nichts verlässt das Gerät'));
      await sheet.locator('input[type=number]').fill('14');
      await shot('1249-teacher-setup');
    });

    await step('It writes in the background and shows how far it is', async () => {
      await page.locator('.ft-modal').getByRole('button', { name: 'Schreiben lassen' }).click();
      await page.locator('.ft-gen', { hasText: 'aussortiert' }).waitFor();
      await shot('1250-lehrer-schreibt', page.locator('.ft-gen'), 'center');
    });

    await step('The report: how many, how diverse, what was sorted out', async () => {
      const report = page.locator('details', { hasText: '14 Beispiele von' });
      await report.waitFor({ timeout: 60000 });
      await report.locator('summary').click();
      const text = await report.innerText();
      assert.ok(/Vielfalt \d+ von 100/.test(text) && text.includes('zu ähnlich') && text.includes('Formatfehler'), text);
      await shot('1251-lehrer-ergebnis', report, 'center');
      await page.locator('.filter-chip', { hasText: 'Lehrer-Modell' }).click();
      await page.waitForFunction(() => document.querySelectorAll('.ft-example').length === 14);
    });

    await step('English and iPhone, light', async () => {
      await english(async () => {
        await page.locator('details', { hasText: '14 examples from' }).waitFor();
      });
      await phone('light', async (p) => {
        await p.goto(`${BASE}/#/feintuning/daten/${set.id}`);
        await p.locator('.ft-tool', { hasText: 'Lehrer-Modell' }).click();
        await p.locator('.ft-modal').waitFor();
        await p.waitForTimeout(500);
        await shot('1252-handy-lehrer', null, null, p);
      });
    });
  },
});
