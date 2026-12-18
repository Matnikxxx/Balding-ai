const { chromium } = require('playwright');
// Browser walk of the payment flow: referral signup, 0 credits, order, proof, owner approval, scan charge.
// Usage: node tests/payment_flow.js <baseUrlNoSlash> <chart.png> <proof.png> <outDir> <ownerPassword>
const [B, CHART, PROOF, OUT, OWNER_PW] = process.argv.slice(2);
const errs=[];
function watch(p, who){ p.on('pageerror', e=>errs.push(who+' PAGEERR '+e.message)); p.on('console', m=>{ if(m.type()==='error') errs.push(who+' CONSOLE '+m.text()); }); }
(async () => {
  const b = await chromium.launch();
  const vp = { viewport: { width: 390, height: 844 }, deviceScaleFactor: 2 };
  // referrer
  const rc = await b.newContext(vp); const r = await rc.newPage(); watch(r,'ref');
  await r.goto(B+'/'); await r.screenshot({path:OUT+'/01_landing.png'});
  await r.click('text=Create Account');
  await r.fill('input[name=email]','ref@example.test'); await r.fill('input[name=username]','referrer'); await r.fill('input[name=password]','referrer password');
  await r.click('button[type=submit]'); await r.waitForSelector('#s-upload:not([hidden])');
  await r.goto(B+'/#/referrals'); await r.waitForSelector('.linkbox'); const link = (await r.textContent('.linkbox')).trim();
  await r.screenshot({path:OUT+'/02_referrals.png'});
  // customer via referral link
  const cc = await b.newContext(vp); const c = await cc.newPage(); watch(c,'cust');
  await c.goto(link); await c.click('text=Create Account');
  await c.fill('input[name=email]','alice@example.test'); await c.fill('input[name=username]','alice'); await c.fill('input[name=password]','alice password 1');
  await c.click('button[type=submit]'); await c.waitForSelector('#s-upload:not([hidden])');
  console.log('cust balance:', await c.textContent('#bal'), '| notice:', await c.textContent('#notice'));
  await c.screenshot({path:OUT+'/03_zero_credits.png'});
  c.on('dialog', d => { console.log('cust dialog:', d.message()); d.accept(); });
  await c.setInputFiles('#file', CHART); await c.click('#btn-continue'); await c.waitForSelector('#s-confirm:not([hidden])');
  await c.click('#btn-analyze'); await c.waitForURL(/pricing/); await c.waitForSelector('#s-page .pack');
  await c.screenshot({path:OUT+'/04_pricing.png', fullPage:true});
  await c.click('#s-page .pack >> nth=0 >> button'); await c.waitForURL(/checkout/); await c.waitForSelector('#s-page form.form');
  const ref = await c.getAttribute('input[name=reference]','placeholder');
  await c.screenshot({path:OUT+'/05_checkout.png', fullPage:true});
  await c.fill('input[name=reference]', ref); await c.setInputFiles('input[name=proof]', PROOF);
  await c.click('#s-page form.form button[type=submit]'); await c.waitForSelector('text=Pending review');
  // owner
  const oc = await b.newContext(vp); const o = await oc.newPage(); watch(o,'owner');
  await o.goto(B+'/#/login'); await o.fill('input[name=login]','owner'); await o.fill('input[name=password]',OWNER_PW);
  await o.click('button[type=submit]'); await o.waitForSelector('#bal:not([hidden])');
  console.log('owner balance chip:', await o.textContent('#bal'));
  await o.goto(B+'/#/admin'); await o.waitForSelector('text=Pending payments');
  await o.screenshot({path:OUT+'/06_admin_pending.png', fullPage:true});
  o.on('dialog', d => { console.log('owner dialog:', d.message()); d.accept(d.type()==='prompt' ? 'FNB-TXN-0001' : undefined); });
  await o.click('button.ok-btn'); await o.waitForSelector('text=None pending.');
  // customer sees credits
  await c.goto(B+'/#/'); await c.reload(); await c.waitForSelector('#bal:not([hidden])');
  const afterApprove = await c.textContent('#bal'); console.log('cust after approve:', afterApprove); if (afterApprove.trim() !== '10 credits') throw new Error('expected 10 credits');
  await c.goto(B+'/#/notifications'); await c.waitForSelector('.card'); await c.screenshot({path:OUT+'/07_notifications.png'});
  await c.goto(B+'/#/'); await c.waitForSelector('#s-upload:not([hidden])');
  await c.setInputFiles('#file', CHART); await c.click('#btn-continue'); await c.waitForSelector('#s-confirm:not([hidden])');
  await c.click('#btn-analyze'); await c.waitForSelector('#s-result:not([hidden])', {timeout:30000}); await c.waitForTimeout(500);
  const afterLong = await c.textContent('#bal'); console.log('cust after LONG:', afterLong); if (afterLong.trim() !== '9 credits') throw new Error('expected 9 credits');
  await c.goto(B+'/#/history'); await c.waitForSelector('.row-card'); await c.screenshot({path:OUT+'/08_history.png'});
  await c.goto(B+'/#/profile'); await c.waitForSelector('text=Credit history'); await c.screenshot({path:OUT+'/09_profile.png', fullPage:true});
  await r.reload(); await r.waitForSelector('#bal:not([hidden])'); const refBal = await r.textContent('#bal'); console.log('referrer after:', refBal); if (refBal.trim() !== '5 credits') throw new Error('expected referrer 5 credits');
  // admin: set balance flow
  await o.goto(B+'/#/admin'); await o.waitForSelector('text=Users'); await o.screenshot({path:OUT+'/10_admin.png', fullPage:true});
  const real = errs.filter((e) => !e.includes('402'));
  console.log(JSON.stringify({ errors: real }));
  if (real.length) process.exit(1);
  await b.close();
})().catch(e=>{console.log('FAIL', e.message, JSON.stringify(errs)); process.exit(1);});
