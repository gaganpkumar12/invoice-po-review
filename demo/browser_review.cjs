// Run after evaluation on a disposable local demo. This changes the BOLT42 receipt.
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const baseURL = process.env.REVIEW_URL || 'http://127.0.0.1:8083';
const url = new URL(baseURL);
assert.equal(url.protocol, 'http:');
assert.ok(['127.0.0.1', 'localhost'].includes(url.hostname));
const path = '/documents/6f672f56-caa0-5b02-8740-a703380e8a79';
const receipt = '/api/orders/PO-4507/receipts/BOLT42';

async function run() {
  const browser = await chromium.launch();
  try {
    const pages = [];
    for (const name of ['Aditi', 'Dev']) {
      const context = await browser.newContext({baseURL, viewport:{width:1280, height:900}});
      const page = await context.newPage();
      page.setDefaultTimeout(8000);
      await page.goto(path);
      await page.getByRole('heading', {name:'INV-7001'}).waitFor();
      await page.getByLabel('Reviewer').fill(name);
      await page.getByLabel('Decision reason').fill('Confirm delivery for ' + name);
      pages.push(page);
    }
    const api = pages[0].request;
    const read = async () => (await api.get('/api' + path)).json();
    assert.equal((await read()).state, 'MATCHED');
    async function pause(page) {
      const [response] = await Promise.all([
        page.waitForResponse(r => r.request().method() === 'POST' && r.url().endsWith('/decision')),
        page.getByRole('button', {name:'Approve'}).click()
      ]);
      assert.equal(response.status(),409);
      await page.getByRole('alert').waitFor();
      assert.equal((await read()).reviewer, null);
    }
    assert.ok((await api.put(receipt, {data:{units:0}})).ok());
    for (const [index, page] of pages.entries()) {
      await pause(page);
      const name = ['Aditi', 'Dev'][index];
      assert.equal(await page.getByLabel('Reviewer').inputValue(),name);
      assert.equal(await page.getByLabel('Decision reason').inputValue(),'Confirm delivery for ' + name);
      await page.getByText('4 units invoiced against 0 received.').waitFor();
      const link = page.locator('.finding a').first();
      assert.equal(await link.getAttribute('href'),'#page-1');
      if (index === 0) {
        await page.getByText('BOLT42 received · 10 → 0 units').waitFor();
        if (process.env.REVIEW_SCREENSHOT) await page.screenshot({path:process.env.REVIEW_SCREENSHOT});
      }
    }
    assert.equal((await read()).state,'REVIEW');
    assert.ok((await api.put(receipt, {data:{units:10}})).ok());
    await pause(pages[1]);
    assert.equal((await read()).state,'MATCHED');
    console.log('Two independent Chromium sessions blocked with HTTP 409. Drafts and evidence links retained. Restoring quantity required a fresh review.');
  } finally {
    await browser.close();
  }
}
run().catch(e => { console.error(e); process.exitCode=1; });
