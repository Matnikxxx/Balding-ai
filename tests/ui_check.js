// Browser check at 320/390/430 px and after rotation: the evidence highlight must sit on the
// same candle pixels. Usage: node tests/ui_check.js <baseUrl> <chart.png> <outDir>
const { chromium } = require("playwright");
const [base, chart, out, user, pass] = process.argv.slice(2);
(async () => {
  const b = await chromium.launch();
  const results = [];
  for (const [w, h] of [[320, 700], [390, 844], [430, 932], [844, 390]]) {
    const p = await b.newPage({ viewport: { width: w, height: h }, deviceScaleFactor: 2 });
    const errs = [];
    p.on("pageerror", (e) => errs.push(e.message));
    await p.goto(base + "#/login");
    await p.fill("input[name=login]", user);
    await p.fill("input[name=password]", pass);
    await p.click("#auth-form button[type=submit]");
    await p.waitForSelector("#s-upload:not([hidden])");
    await p.setInputFiles("#file", chart);
    await p.click("#btn-continue");
    await p.waitForSelector("#s-confirm:not([hidden])");
    await p.click("#btn-analyze");
    await p.waitForSelector("#s-result:not([hidden])", { timeout: 60000 });
    await p.click('.ev[data-id="structure"]');
    const m = await p.evaluate(() => {
      const img = document.querySelector("#res-img"), r = img.getBoundingClientRect();
      const k = r.width / img.naturalWidth;
      const res = window.__lastResult || null;
      const rects = [...document.querySelectorAll("#ov g rect")].map((n) => n.getBoundingClientRect());
      return { k, left: r.left, top: r.top, rects: rects.map((q) => [q.left, q.top, q.width, q.height]),
               scrollW: document.documentElement.scrollWidth, vw: innerWidth };
    });
    const scan = await p.evaluate(async () => (await (await fetch(`/api/scans/${localStorage.getItem("lastScan")}`)).json()).result);
    const cand = scan.evidence.find((e) => e.id === "structure").shapes.find((s) => s.t === "candle");
    const exp = [m.left + cand.x0 * m.k, m.top + cand.y0 * m.k, (cand.x1 - cand.x0) * m.k, (cand.y1 - cand.y0) * m.k];
    const got = m.rects.find((q) => Math.abs(q[0] - exp[0]) < 2 && Math.abs(q[1] - exp[1]) < 2);
    const ok = !!got && Math.abs(got[2] - exp[2]) < 2 && Math.abs(got[3] - exp[3]) < 2;
    await p.locator("#stage-box").screenshot({ path: `${out}/highlight_${w}x${h}.png` });
    await p.screenshot({ path: `${out}/page_${w}x${h}.png`, fullPage: true });
    results.push({ viewport: `${w}x${h}`, highlightAligned: ok, horizontalScroll: m.scrollW > m.vw, pageErrors: errs });
    await p.close();
  }
  console.log(JSON.stringify(results));
  await b.close();
})();
