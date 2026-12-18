const { chromium } = require('playwright');
// Milestone D browser walk. Usage: node tests/d_flow.js <base> <chart.png> <outDir> <password>
const [B, CHART, OUT, PW] = process.argv.slice(2);
const errs = [];
const check = (c, m) => { if (!c) throw new Error(m); };
let T = null;
(async () => {
  const b = await chromium.launch();
  const res = [];
  for (const w of [320, 390, 430]) {
    const ctx = await b.newContext({ viewport: { width: w, height: 844 }, deviceScaleFactor: w === 390 ? 2 : 1 });
    const t = await ctx.newPage(); T = t;
    t.on('pageerror', e => errs.push(w + ' PAGEERR ' + e.message));
    t.on('console', m => { if (m.type() === 'error') errs.push(w + ' CONSOLE ' + m.text()); });
    t.on('dialog', d => d.accept(d.type() === 'prompt' ? PW : undefined));
    await t.goto(B + '/#/login'); await t.fill('input[name=login]', 'owner'); await t.fill('input[name=password]', PW);
    await t.click('button[type=submit]'); await t.waitForSelector('#dash .switch');
    const hscroll = async () => t.evaluate(() => document.documentElement.scrollWidth > innerWidth + 1);
    if (w === 390) {
      // a signal shows its tracked outcome
      await t.setInputFiles('#file', CHART); await t.click('#btn-continue'); await t.waitForSelector('#s-confirm:not([hidden])');
      await t.click('#btn-analyze'); await t.waitForSelector('text=Tracked outcome:', { timeout: 60000 });
      await t.goto(B + '/#/history'); await t.waitForSelector('text=Unverified'); await t.screenshot({ path: OUT + '/d01_history.png' });
      // backtest: price + coverage before paying, then the report
      await t.goto(B + '/#/backtest'); await t.waitForSelector('text=FICTIONAL');
      await t.click('.pills >> text=1H'); await t.click('text=Check data and price');
      await t.waitForSelector('text=Confirm — included'); check((await t.textContent('#s-page')).includes('candles'), 'coverage shown');
      await t.screenshot({ path: OUT + '/d02_backtest_confirm.png', fullPage: true });
      await t.click('text=Confirm — included'); await t.waitForSelector('text=Backtest report', { timeout: 300000 });
      await t.screenshot({ path: OUT + '/d03_backtest_report.png', fullPage: true });
      await t.goto(B + '/#/accuracy'); await t.waitForSelector('text=All published signals');
      check((await t.textContent('#s-page')).includes('No licensed market-data source'), 'honest no-source notice');
      await t.screenshot({ path: OUT + '/d04_accuracy.png', fullPage: true });
      await t.goto(B + '/#/admin'); await t.click('text=Operations: pause'); await t.waitForSelector('text=Usage and processing cost');
      await t.click('text=Pause now'); await t.waitForSelector('text=Customers are PAUSED');
      await t.screenshot({ path: OUT + '/d05_ops.png', fullPage: true });
      await t.click('text=Resume'); await t.waitForSelector('text=Running');
      await t.click('text=Readiness checklist'); await t.waitForSelector('text=Not ready for real customers yet.');
      await t.locator('text=Readiness checklist').scrollIntoViewIfNeeded(); await t.screenshot({ path: OUT + '/d06_readiness.png', fullPage: true });
    }
    const pages = {};
    for (const h of ['#/accuracy', '#/backtest', '#/history', '#/admin']) {
      await t.goto(B + '/' + h); await t.waitForTimeout(700); pages[h] = await hscroll();
    }
    res.push({ width: w, horizontalScroll: pages });
    await ctx.close();
  }
  console.log(JSON.stringify({ res, errors: errs }));
  for (const r of res) for (const [h, v] of Object.entries(r.horizontalScroll)) check(!v, `horizontal scroll at ${r.width}px on ${h}`);
  if (errs.length) process.exit(1);
  await b.close();
})().catch(async e => { if (T) await T.screenshot({ path: OUT + '/FAIL.png', fullPage: true }).catch(() => {}); console.log('FAIL', e.message, JSON.stringify(errs)); process.exit(1); });
