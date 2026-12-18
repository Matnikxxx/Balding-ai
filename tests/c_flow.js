const { chromium } = require('playwright');
// Milestone C browser walk. Usage: node tests/c_flow.js <base> <chartsDir> <outDir> <password>
const [B, DIR, OUT, PW] = process.argv.slice(2);
const fs = require('fs');
const errs = [], log = (...a) => console.log(...a);
function watch(p, who) { p.on('pageerror', e => errs.push(who + ' PAGEERR ' + e.message)); p.on('console', m => { if (m.type() === 'error') errs.push(who + ' CONSOLE ' + m.text()); }); }
let T = null;
const check = (cond, msg) => { if (!cond) throw new Error(msg); };
(async () => {
  const b = await chromium.launch();
  const vp = { viewport: { width: 390, height: 844 }, deviceScaleFactor: 2 };
  // public pages, logged out
  const pc = await b.newContext(vp); const p = await pc.newPage(); watch(p, 'public');
  await p.goto(B + '/'); await p.waitForSelector('text=How it works'); await p.waitForSelector('.pack');
  check(await p.locator('#landing-more .pack').count() === 6, 'six pricing cards');
  check(await p.isVisible('text=Illustrative example on a computer-generated'), 'illustration labelled');
  await p.screenshot({ path: OUT + '/c01_landing.png', fullPage: true });
  await p.goto(B + '/about'); await p.waitForSelector('text=About Balding AI'); await p.screenshot({ path: OUT + '/c02_about.png' });
  await p.goto(B + '/faq'); await p.waitForSelector('text=Does it fetch live prices?');
  const sw = await p.evaluate(async () => { const r = await navigator.serviceWorker.ready; return !!r.active; });
  check(sw, 'service worker active');

  // trader with credits (seeded by the test)
  const tc = await b.newContext(vp); const t = await tc.newPage(); T = t; watch(t, 'trader');
  const dialogs = []; t.on('dialog', d => { dialogs.push(d.message()); d.accept(); });
  await t.goto(B + '/#/login'); await t.fill('input[name=login]', 'trader'); await t.fill('input[name=password]', PW);
  await t.click('button[type=submit]'); await t.waitForSelector('#dash .switch');
  log('trader balance', await t.textContent('#bal'));
  await t.check('#dash input[role=switch]'); await t.waitForTimeout(300);
  await t.screenshot({ path: OUT + '/c03_dashboard.png' });
  // MTF single scan
  await t.setInputFiles('#file', DIR + '/primary.png'); await t.click('#btn-continue'); await t.waitForSelector('#s-confirm:not([hidden])');
  await t.waitForSelector('#mtf-step:not([hidden])'); check((await t.textContent('#mtf-step')).includes('1H'), 'asks for 1H');
  await t.click('#mtf-step label.btn'); // marks the picker for the second screenshot
  await t.setInputFiles('#file', DIR + '/htf.png'); await t.waitForSelector('#s-preview:not([hidden])');
  await t.click('#btn-continue'); await t.waitForSelector('text=✓ 1H screenshot added.');
  await t.screenshot({ path: OUT + '/c04_mtf_step.png', fullPage: true });
  await t.click('#btn-analyze'); await t.waitForSelector('#s-result:not([hidden])', { timeout: 60000 });
  await t.waitForSelector('text=HTF CONFIRMED');
  const bal1 = (await t.textContent('#bal')).trim(); log('after LONG', bal1); check(bal1 === '6 credits', 'charged 1');
  await t.locator('h3:has-text("Multi-Timeframe Confirmation")').scrollIntoViewIfNeeded();
  await t.screenshot({ path: OUT + '/c05_mtf_result.png', fullPage: true });
  // calculator
  await t.click('text=Position size calculator');
  await t.fill('input[name=balance]', '10000'); await t.fill('input[name=risk_pct]', '1'); await t.fill('input[name=rate]', '18.5');
  await t.click('details >> text=Calculate'); await t.waitForSelector('text=rounded down');
  await t.locator('text=Position size calculator').scrollIntoViewIfNeeded(); await t.screenshot({ path: OUT + '/c06_calculator.png' });
  // journal
  await t.click('text=Log This Trade'); await t.waitForURL(/journal/); await t.waitForSelector('#s-page details.card');
  await t.click('#s-page details.card >> nth=1 >> summary');
  await t.selectOption('select[name=decision]', 'taken'); await t.selectOption('select[name=state]', 'closed');
  await t.fill('input[name=pnl]', '250'); await t.selectOption('select[name=emotion]', 'Patient');
  await t.fill('textarea[name=notes]', 'Waited for the retest.');
  await t.click('text=Save'); await t.waitForSelector('text=Win rate from 1 closed');
  await t.screenshot({ path: OUT + '/c07_journal.png', fullPage: true });
  // Scan All
  await t.goto(B + '/#/scan-all'); await t.waitForSelector('text=Add screenshots');
  await t.click('.pills >> text=15M'); await t.waitForSelector('.pills [aria-pressed=true]');
  const files = fs.readdirSync(DIR + '/batch').map(f => DIR + '/batch/' + f);
  await t.setInputFiles('#sa-many', files.slice(0, 17));
  await t.waitForFunction(() => document.querySelectorAll('.sa-item .ok').length === 17, null, { timeout: 120000 });
  await t.click('text=Check all 18'); await t.waitForSelector('text=Fix these before paying');
  check((await t.textContent('#s-page')).includes('Missing'), 'missing market reported before pay');
  await t.screenshot({ path: OUT + '/c08_scanall_missing.png' });
  await t.setInputFiles('#sa-many', files.slice(17));
  await t.waitForFunction(() => document.querySelectorAll('.sa-item .ok').length === 18, null, { timeout: 60000 });
  await t.click('text=Check all 18'); await t.waitForSelector('text=Confirm Scan All');
  check((await t.textContent('#s-page')).includes('Balance: 6 credits → 1 after this.'), 'confirm shows balance');
  await t.screenshot({ path: OUT + '/c09_scanall_confirm.png' });
  await t.dblclick('text=Confirm — pay 5 credits');  // double tap
  await t.waitForURL(/batch/); await t.waitForSelector('text=Done: 18 of 18 checked', { timeout: 240000 });
  await t.screenshot({ path: OUT + '/c10_batch_results.png', fullPage: true });
  await t.reload(); await t.waitForSelector('#bal:not([hidden])');
  const bal2 = (await t.textContent('#bal')).trim(); log('after batch', bal2); check(bal2 === '1 credit', 'charged 5 once');
  // offline: a paid action is refused at once, nothing is queued
  await t.goto(B + '/#/'); await t.waitForSelector('#s-upload:not([hidden])');
  await t.setInputFiles('#file', DIR + '/primary.png'); await t.click('#btn-continue'); await t.waitForSelector('#s-confirm:not([hidden])');
  await tc.setOffline(true); await t.click('#btn-analyze'); await t.waitForTimeout(500);
  check(dialogs.some(d => d.includes('offline')), 'offline message'); await tc.setOffline(false);
  await t.reload(); await t.waitForSelector('#bal:not([hidden])'); check((await t.textContent('#bal')).trim() === '1 credit', 'nothing charged offline');
  // logout: the cache holds only the public shell
  await t.goto(B + '/#/profile'); await t.click('text=Log out'); await t.waitForSelector('#s-landing:not([hidden])');
  const cached = await t.evaluate(async () => { const out = []; for (const k of await caches.keys()) for (const r of await (await caches.open(k)).keys()) out.push(new URL(r.url).pathname); return out; });
  log('cached', JSON.stringify(cached));
  check(cached.length && cached.every(u => !u.startsWith('/api/')), 'no api in cache');
  const real = errs.filter(e => !/40[24]|ERR_INTERNET_DISCONNECTED|Failed to fetch/.test(e));
  console.log(JSON.stringify({ errors: real }));
  if (real.length) process.exit(1);
  await b.close();
})().catch(async e => { if (T) { await T.screenshot({ path: OUT + '/FAIL.png', fullPage: true }).catch(() => {}); console.log('PAGE', (await T.textContent('body').catch(() => '')).slice(0, 1500)); } console.log('FAIL', e.message, JSON.stringify(errs)); process.exit(1); });
