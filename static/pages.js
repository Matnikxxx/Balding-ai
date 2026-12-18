"use strict";
/* Milestone C pages: dashboard extras, Scan All 18 Markets, journal, accuracy, public pages, owner site settings.
   Uses $, el, api, show, S (app.js) and ME, page, post, opId, fmtDate, err, setNav (account.js). */

/* ---------------- dashboard (logged-in home) ---------------- */
function dashboard() {
  const d = $("#dash");
  const lastBatch = localStorage.getItem("lastBatch");
  d.replaceChildren(
    el("div", { class: "card small" },
      el("label", { class: "switch" },
        el("input", { type: "checkbox", role: "switch", checked: ME.mtf_enabled || null, onchange: async (e) => {
          try { const r = await post("/api/settings", { mtf_enabled: e.target.checked }); ME = r.user; }
          catch (x) { e.target.checked = !e.target.checked; alert(x.message); }
        } }),
        el("span", {}, el("b", {}, "Multi-Timeframe Confirmation"),
          el("span", { class: "dim" }, " — also upload the next higher timeframe; its structure adds +10 or −10 confluence. No extra cost.")))),
    el("div", { class: "row" },
      el("a", { class: "btn wide", href: "#/scan-all" }, "Scan All 18 Markets"),
      el("a", { class: "btn wide ghost", href: "#/backtest" }, "Backtest"),
      el("a", { class: "btn wide ghost", href: "#/history" }, "History"),
      el("a", { class: "btn wide ghost", href: "#/pricing" }, "Pricing")),
    lastBatch ? el("div", { class: "card small" }, "Your last Scan All is saved. ", el("a", { class: "btn", href: `#/batch/${lastBatch}` }, "Open Scan All")) : null);
}

/* ---------------- Scan All 18 Markets ---------------- */
const SA = JSON.parse(sessionStorage.getItem("scanAll") || "null") || { tf: null, items: {}, op: null };
const saveSA = () => sessionStorage.setItem("scanAll", JSON.stringify(SA));

async function scanAll() {
  if (!S.meta) S.meta = await api("/api/markets");
  const status = el("div", { "aria-live": "polite" });
  const list = el("div");
  const many = el("input", { type: "file", accept: "image/png,image/jpeg", multiple: true, hidden: true, id: "sa-many",
    onchange: async (e) => { const files = [...e.target.files]; e.target.value = ""; await addFiles(files, null, status); render(); } });
  function render() {
    list.replaceChildren();
    for (const [cat, ms] of Object.entries(S.meta.markets)) {
      list.append(el("h3", {}, cat));
      for (const [k, name] of ms) {
        const it = SA.items[k];
        const one = el("input", { type: "file", accept: "image/png,image/jpeg", hidden: true, id: `sa-${k}`,
          onchange: async (e) => { const f = e.target.files[0]; e.target.value = ""; if (f) { await addFiles([f], k, status); render(); } } });
        list.append(el("div", { class: "card row-card sa-item" },
          el("div", {}, el("b", {}, name),
            el("div", { class: it ? (it.issue ? "bad" : "ok") : "dim" }, it ? (it.issue || "✓ ready") : "missing")),
          el("label", { class: "btn", for: `sa-${k}` }, it ? "Replace" : "Add"), one));
      }
    }
  }
  page("Scan All 18 Markets",
    el("p", { class: "hint" }, "Upload one screenshot per market, all on the same timeframe. Every image is checked before you pay. Price: 5 credits for all 18 (Owner/Unlimited: included). NO TRADE results still count as checked."),
    ME.mtf_enabled ? el("p", { class: "dim" }, "Multi-Timeframe is not applied in Scan All; open a single scan to confirm with a higher timeframe.") : null,
    el("div", { class: "pills" }, ...S.meta.timeframes.map((t) => el("button", { class: "chip", "aria-pressed": String(SA.tf === t),
      onclick: () => { SA.tf = t; saveSA(); scanAll(); } }, t))),
    el("label", { class: "big-btn", for: "sa-many" }, "Add screenshots (choose many)"), many,
    el("p", { class: "dim" }, "Each screenshot is matched to its market from the name printed on the chart. Unmatched images are listed so you can add them by hand."),
    status, list,
    el("button", { class: "big-btn", onclick: () => checkAndConfirm(status) }, "Check all 18"));
  render();
}

async function addFiles(files, market, status) {
  const unmatched = [];
  for (const [n, f] of files.entries()) {
    status.textContent = `Checking image ${n + 1} of ${files.length}…`;
    try {
      const fd = new FormData(); fd.append("image", f, "chart.png"); fd.append("check", "1");
      const u = await api("/api/uploads", { method: "POST", body: fd });
      const k = market || u.detected_market;
      if (!k) { unmatched.push(f.name); continue; }
      const issues = [];
      if (u.read_issue) issues.push("Unreadable: " + u.read_issue);
      if (market && u.detected_market && u.detected_market !== market) issues.push(`This screenshot shows ${u.detected_market}.`);
      if (SA.tf && u.detected_timeframe && u.detected_timeframe !== SA.tf) issues.push(`This screenshot shows ${u.detected_timeframe}, not ${SA.tf}.`);
      SA.items[k] = { upload_id: u.upload_id, issue: issues.join(" ") || null };
      SA.op = null; saveSA();
    } catch (e) { status.textContent = e.message; return; }
  }
  status.replaceChildren(unmatched.length ? el("p", { class: "bad" }, `Market name not readable on: ${unmatched.join(", ")}. Use Add next to the right market.`) : "");
}

async function checkAndConfirm(status) {
  if (!SA.tf) { status.textContent = "Choose a timeframe first."; return; }
  const items = Object.entries(SA.items).map(([market, it]) => ({ market, upload_id: it.upload_id }));
  try {
    const r = await post("/api/batches/precheck", { timeframe: SA.tf, items });
    if (!r.ok) {
      status.replaceChildren(el("div", { class: "card warn" }, el("b", {}, "Fix these before paying (nothing was charged):"),
        el("ul", {}, ...r.problems.map((p) => el("li", {}, `${p.market || ""} ${p.issue}`)))));
      status.scrollIntoView({ block: "start" });
      return;
    }
    if (!SA.op) { SA.op = opId(); saveSA(); }  // one op id per confirmation: a double tap cannot charge twice
    const go = el("button", { class: "big-btn", onclick: async () => {
      go.disabled = true; go.textContent = "Starting…";
      try {
        const b = await post("/api/batches", { timeframe: SA.tf, items, op_id: SA.op });
        localStorage.setItem("lastBatch", b.batch_id);
        sessionStorage.removeItem("scanAll"); Object.assign(SA, { tf: null, items: {}, op: null });
        location.hash = `#/batch/${b.batch_id}`;
      } catch (e) {
        go.disabled = false; go.textContent = "Confirm";
        if (e.status === 402) { alert(e.message); location.hash = "#/pricing"; } else alert(e.message);
      }
    } }, r.free ? "Confirm — included" : `Confirm — pay ${r.price} credits`);
    page("Confirm Scan All",
      el("div", { class: "card" }, el("p", {}, el("b", {}, r.label)), el("p", {}, `Timeframe: ${SA.tf} · 18 of 18 screenshots checked.`),
        el("p", {}, r.free ? "Your plan includes Scan All." : `Balance: ${r.balance} credits → ${r.balance - r.price} after this.`)),
      r.enough ? go : el("div", {}, el("p", { class: "bad" }, `Scan All needs ${r.price} credits. You have ${r.balance}.`), el("a", { class: "big-btn", href: "#/pricing" }, "Buy credits")),
      el("a", { class: "btn wide ghost", href: "#/scan-all" }, "Back"));
  } catch (e) { status.replaceChildren(err(e)); }
}

async function batchPage(id) {
  let b;
  try { b = await api(`/api/batches/${id}`); } catch (e) { page("Scan All", err(e)); return; }
  const sig = (s) => el("a", { class: "card row-card", href: `#/scan/${s.scan_id}` },
    el("div", {}, el("b", { class: s.decision === "LONG" ? "ok" : "bad" }, (s.decision === "LONG" ? "▲ " : "▼ ") + s.decision), ` ${s.market_name}`,
      el("div", { class: "mono dim" }, `E ≈${s.entry} · SL ≈${s.sl} · TP ≈${s.tp} · ${s.rr}R`)),
    el("b", {}, `${s.score}/100`));
  page(`Scan All · ${b.timeframe}`,
    el("div", { class: "card" }, el("b", { role: "status" }, b.status === "running" ? `${b.progress}${b.current ? ` · now: ${b.current}` : ""}` : b.status === "done" ? `Done: ${b.progress}` : `Stopped: ${b.error || "failed"}`),
      el("div", { class: "bar" }, el("i", { style: `width:${Math.round(100 * b.checked / b.total)}%` })),
      el("p", { class: "dim" }, b.refunded ? `${b.credits_charged} credits were refunded.` : b.credits_charged ? `${b.credits_charged} credits charged once for all 18.` : "Included — 0 credits."),
      b.status === "running" ? el("p", { class: "hint" }, "Keeps running if you close the app. Reopen to see progress.") : null),
    el("h3", {}, `Signals (${b.signals.length}) — highest confluence first`),
    ...(b.signals.length ? b.signals.map(sig) : [el("p", { class: "dim" }, b.status === "running" ? "None yet." : "No valid setups on these charts.")]),
    el("h3", {}, `NO TRADE (${b.no_trade.length})`),
    ...b.no_trade.map((s) => el("a", { class: "card row-card", href: `#/scan/${s.scan_id}` }, el("div", {}, el("b", {}, s.market_name), el("div", { class: "dim" }, s.reason || s.decision)))),
    b.failures.length ? el("h3", {}, `Could not analyse (${b.failures.length})`) : null,
    ...b.failures.map((s) => el("div", { class: "card row-card" }, el("b", {}, s.market_name), el("span", { class: "bad" }, s.error))));
  if (b.status === "running") setTimeout(() => { if (location.hash === `#/batch/${id}`) batchPage(id); }, 1500);
  else refreshMe().catch(() => {});
}

/* ---------------- journal ---------------- */
const JF = {};
async function journalPage() {
  const q = new URLSearchParams(Object.entries(JF).filter(([, v]) => v)).toString();
  let j;
  try { j = await api("/api/journal" + (q ? "?" + q : "")); } catch (e) { page("Journal", err(e)); return; }
  const s = j.summary;
  if (!S.meta) S.meta = await api("/api/markets");
  const sel = (name, opts, label) => el("label", { class: "field" }, el("span", {}, label), el("select", { onchange: (e) => { JF[name] = e.target.value; journalPage(); } },
    el("option", { value: "" }, "All"), ...opts.map(([v, t]) => el("option", { value: v, selected: JF[name] === v || null }, t))));
  const date = (name, label) => el("label", { class: "field" }, el("span", {}, label), el("input", { type: "date", value: JF[name] || "", onchange: (e) => { JF[name] = e.target.value; journalPage(); } }));
  const money = (v) => v == null ? "—" : `R${v.toFixed(2)}`;
  page("Trade journal",
    el("p", { class: "hint" }, "Private to you. Scanner levels are read-only; your fills, fees and P&L are what you enter from your broker."),
    el("details", { class: "card" }, el("summary", { class: "btn" }, "Filters"),
      el("div", { class: "grid2" },
        sel("market", Object.values(S.meta.markets).flat(), "Market"), sel("timeframe", S.meta.timeframes.map((t) => [t, t]), "Timeframe"),
        sel("result", [["win", "Win"], ["loss", "Loss"], ["breakeven", "Breakeven"], ["open", "Open"], ["skipped", "Skipped"], ["unknown", "Result unknown"], ["unlogged", "Not filled in"]], "Result"),
        date("from", "From"), date("to", "To"))),
    el("div", { class: "stats" },
      stat("Logged", s.total), stat("Taken / skipped", `${s.taken} / ${s.skipped}`),
      stat("Win rate", s.win_rate == null ? "—" : `${s.win_rate}%`), stat("Net P&L", money(s.net_pnl))),
    el("p", { class: "dim" }, `Win rate from ${s.win_rate_denominator} closed trades with a known result (${s.wins} wins, ${s.losses} losses, ${s.breakeven} breakeven). ` +
      `Skipped trades are not losses. ${s.unknown_result} closed without P&L or fills are not counted. Net P&L from ${s.net_pnl_trades} trades with broker P&L. ` +
      `Average R ${s.avg_r == null ? "—" : s.avg_r} from ${s.avg_r_trades} trades with fills.`),
    s.best ? el("p", { class: "dim" }, `Best: ${s.best.market} ${s.best.pnl != null ? money(s.best.pnl) : s.best.achieved_r + "R"} · Worst: ${s.worst.market} ${s.worst.pnl != null ? money(s.worst.pnl) : s.worst.achieved_r + "R"}`) : null,
    Object.keys(s.by_market).length ? el("p", { class: "dim" }, "By market: " + Object.entries(s.by_market).map(([m, v]) => `${m} ${v.wins}W/${v.losses}L of ${v.count}`).join(" · ")) : null,
    el("a", { class: "btn", href: "/api/journal/export.csv" + (q ? "?" + q : ""), download: "balding-journal.csv" }, "Export CSV"),
    ...(j.entries.length ? j.entries.map((e) => journalCard(e, j)) : [el("p", {}, "Nothing logged yet. Tap “Log This Trade” under a LONG or SHORT result.")]));
}

function journalCard(e, j) {
  const inp = (name, label, extra = {}) => el("label", { class: "field" }, el("span", {}, label), el("input", { name, value: e[name] ?? "", autocomplete: "off", ...extra }));
  const pick = (name, label, opts) => el("label", { class: "field" }, el("span", {}, label), el("select", { name },
    el("option", { value: "" }, "—"), ...opts.map((o) => el("option", { value: o, selected: e[name] === o || null }, o))));
  const msg = el("p", { role: "status" });
  const form = el("form", { class: "form", onsubmit: async (ev) => {
    ev.preventDefault();
    const v = Object.fromEntries(new FormData(form));
    for (const k of Object.keys(v)) if (v[k] === "") v[k] = null;
    try { await post(`/api/journal/${e.id}`, v); journalPage(); } catch (x) { msg.replaceChildren(err(x)); }
  } },
    el("div", { class: "grid2" }, pick("decision", "Decision", ["taken", "skipped"]), pick("state", "State", ["open", "closed"]),
      inp("fill_entry", "My entry fill", { inputmode: "decimal" }), inp("fill_exit", "My exit fill", { inputmode: "decimal" }),
      inp("quantity", "Quantity / lots", { inputmode: "decimal" }), inp("fees", "Fees (R)", { inputmode: "decimal" }),
      inp("pnl", "P&L from broker (R)", { inputmode: "decimal" }), pick("exit_reason", "Exit", j.exit_reasons)),
    pick("emotion", "How I felt", j.emotions),
    el("label", { class: "field" }, el("span", {}, "Notes (max 500)"), el("textarea", { name: "notes", maxlength: 500, rows: 3 }, e.notes || "")),
    el("div", { class: "row" }, el("button", { class: "btn" }, "Save"),
      el("button", { type: "button", class: "btn ghost", onclick: async () => { if (confirm("Delete this journal entry?")) { await post(`/api/journal/${e.id}/delete`); journalPage(); } } }, "Delete")), msg);
  const resCls = { win: "ok", loss: "bad" }[e.result] || "dim";
  return el("details", { class: "card" },
    el("summary", { class: "row-card" }, el("div", {}, el("b", { class: e.direction === "LONG" ? "ok" : "bad" }, e.direction), ` ${e.market} · ${e.timeframe}`,
      el("div", { class: "dim" }, fmtDate(e.signal_at))), el("b", { class: resCls }, e.result + (e.achieved_r != null ? ` · ${e.achieved_r}R` : ""))),
    el("p", { class: "mono dim" }, `Signal (read-only): E ≈${e.signal.entry} · SL ≈${e.signal.sl} · TP ≈${e.signal.tp}`),
    el("a", { class: "btn ghost", href: `#/scan/${e.scan_id}` }, "Open signal"), form);
}

/* ---------------- public pages ---------------- */
let SITE = null;
async function landing() {
  const more = $("#landing-more");
  try { SITE = SITE || await api("/api/site"); } catch { SITE = { tagline: null, testimonials: [] }; }
  if (SITE.tagline) $(".hero-tag").textContent = SITE.tagline;
  if (more.dataset.done) return;
  more.dataset.done = "1";
  let packs = [];
  try { packs = (await api("/api/packages")).packages; } catch { /* pricing link still works */ }
  const meta = await api("/api/markets").catch(() => null);
  more.append(
    el("h2", {}, "How it works"),
    el("ol", { class: "steps" },
      el("li", {}, "Take a screenshot of your own chart with the prices on the right visible."),
      el("li", {}, "Upload it and confirm the market and timeframe."),
      el("li", {}, "Balding AI reads the candles and the printed prices, then checks the structure."),
      el("li", {}, "You get LONG, SHORT or NO TRADE, with every reason marked on your screenshot.")),
    el("h2", {}, "Illustrative example"),
    el("figure", { class: "card" }, el("img", { src: "/static/img/example-long.png", alt: "Example: a fictional EURUSD chart with a bullish CHoCH, order block entry, stop and target marked", class: "ex-img" }),
      el("figcaption", { class: "dim" }, "Illustrative example on a computer-generated, fictional chart. Not a real trade, not a performance claim.")),
    el("h2", {}, "What it looks for (ICT / SMC)"),
    ...[["Break of Structure (BOS)", "A candle CLOSES beyond the last swing in the trend's direction. A wick alone does not count."],
      ["Change of Character (CHoCH)", "The first close beyond a swing against the previous trend: a possible reversal."],
      ["Order Block (OB)", "The last opposite candle before a strong move that broke structure."],
      ["Fair Value Gap (FVG)", "A three-candle gap the market moved through too fast to trade both sides."],
      ["Liquidity sweep", "A wick through an obvious high or low that closes back inside."],
      ["Premium / discount", "Longs are taken in the lower half of the range, shorts in the upper half."]]
      .map(([t, d]) => el("details", { class: "card small" }, el("summary", {}, el("b", {}, t)), el("p", {}, d))),
    meta ? el("h2", {}, "18 markets") : null,
    meta ? el("div", { class: "card small" }, ...Object.entries(meta.markets).map(([c, ms]) => el("p", {}, el("b", {}, c + ": "), ms.map(([, n]) => n).join(", ")))) : null,
    el("h2", {}, "Accuracy"),
    el("p", {}, "Published signals are tracked against independent price data. No win rate is shown until at least 10 signals are resolved. ", el("a", { href: "#/accuracy" }, "See the accuracy page.")),
    el("h2", {}, "Pricing"),
    el("div", { class: "packs" }, ...packs.map((p) => el("div", { class: "card pack" + (p.code === "UNLIMITED" ? " unl" : "") },
      p.label ? el("div", { class: "pill" }, p.label) : null, el("h3", {}, p.name), el("div", { class: "pack-price mono" }, p.price),
      el("div", {}, p.credits ? `${p.credits} credits` : `${p.days} days unlimited`)))),
    el("p", { class: "hint" }, "1 credit per LONG or SHORT signal. NO TRADE, retakes and failures are free. Scan All 18 Markets: 5 credits."),
    SITE.counters ? el("p", { class: "dim" }, `${SITE.counters.users} accounts · ${SITE.counters.valid_scans} signals delivered (live counts).`) : null,
    SITE.testimonials.length ? el("h2", {}, "What customers say") : null,
    ...SITE.testimonials.map((t) => el("blockquote", { class: "card small" }, `“${t.text}”`, el("div", { class: "dim" }, "— " + t.author))),
    el("h2", {}, "FAQ"), ...faqItems(),
    footer());
}
function footer() {
  return el("footer", { class: "foot" }, el("a", { href: "/about" }, "About"), " · ", el("a", { href: "/faq" }, "FAQ"), " · ", el("a", { href: "#/pricing" }, "Pricing"),
    el("p", { class: "dim" }, "Balding AI explains price action on your own screenshot. It is not financial advice, does not place trades, and does not promise profits. Trading carries risk."));
}
const FAQ = [
  ["Does it fetch live prices?", "No. It reads only the screenshot you upload: the candles and the prices printed on the right. It never swaps in another chart."],
  ["What does a scan cost?", "1 credit, only when a LONG or SHORT signal is delivered. NO TRADE, retake requests and failures cost nothing. Scan All 18 Markets costs 5 credits flat."],
  ["Why NO TRADE?", "When the structure, zone, location or risk-to-reward is not clear, it says so and tells you what to wait for. That is a result, not an error."],
  ["Why are prices marked ≈?", "Prices between printed labels are estimated from pixel positions. The reading error is shown with every result."],
  ["How do I pay?", "By bank transfer in rand. Credits are added once the owner confirms the transfer."],
  ["What is a backtest?", "It re-draws past charts candle by candle, reads each with the same scanner, and checks what happened next. 2 credits per completed run, refunded if it fails. It needs licensed historical data; until the owner connects some, it is switched off."],
  ["What is a retake?", "When the prices on the right, the candles or the market name cannot be read reliably, you are asked for a clearer screenshot instead of getting a guess. It costs nothing."],
  ["How does Unlimited renew?", "There is no automatic debit. Buy another 30 days before or after it ends; renewing early adds 30 days to the current end date. Your credits are kept."],
  ["How do I install it on my phone?", "iPhone: open the site in Safari, tap Share, then Add to Home Screen. Android: open it in Chrome, tap the menu, then Install app or Add to Home screen."],
  ["Is it financial advice?", "No. It is an educational tool that explains structure on your chart. You decide whether to trade."],
];
function faqItems() { return FAQ.map(([q, a]) => el("details", { class: "card small" }, el("summary", {}, el("b", {}, q)), el("p", {}, a))); }
function aboutPage() {
  page("About Balding AI",
    el("p", {}, "Balding AI reads a screenshot of your own trading chart, finds ICT / Smart Money Concepts structure with pure price action (no indicators), and marks the evidence on the same image."),
    el("p", {}, "Every price it shows was read from your chart's right-hand scale, with its estimated error. When the chart cannot be read reliably it asks for a better screenshot instead of guessing."),
    el("p", {}, "It does not log in to brokers, place orders, predict news, or promise profits."), footer());
}
function faqPage() { page("FAQ", ...faqItems(), footer()); }

/* ---------------- owner: public site settings ---------------- */
async function loadSite(box) {
  const s = await api("/api/admin/site");
  const tag = el("input", { value: s.tagline, maxlength: 120, "aria-label": "Tagline" });
  const text = el("textarea", { rows: 2, maxlength: 600, "aria-label": "Testimonial text", placeholder: "Customer's words (with their permission)" });
  const who = el("input", { maxlength: 60, "aria-label": "Testimonial author", placeholder: "Name or initials" });
  const save = async (body) => { try { await post("/api/admin/site", body); SITE = null; loadSite(box); } catch (e) { alert(e.message); } };
  box.replaceChildren(
    el("label", { class: "field" }, el("span", {}, "Tagline"), tag), el("button", { class: "btn", onclick: () => save({ tagline: tag.value }) }, "Save tagline"),
    el("label", { class: "switch" }, el("input", { type: "checkbox", checked: s.show_counters || null, onchange: (e) => save({ show_counters: e.target.checked }) }),
      el("span", {}, "Show live counts (accounts, signals delivered) on the landing page")),
    el("h3", {}, "Testimonials (only real customers, with permission)"), text, who,
    el("button", { class: "btn", onclick: async () => { try { await post("/api/admin/testimonials", { text: text.value, author: who.value }); loadSite(box); } catch (e) { alert(e.message); } } }, "Add (hidden until published)"),
    ...s.testimonials.map((t) => el("div", { class: "card small" }, `“${t.text}” — ${t.author}`,
      el("div", { class: "row" },
        el("button", { class: "btn", onclick: async () => { await post(`/api/admin/testimonials/${t.id}`, { published: !t.published }); loadSite(box); } }, t.published ? "Hide" : "Publish"),
        el("button", { class: "btn ghost", onclick: async () => { if (confirm("Delete this testimonial?")) { await post(`/api/admin/testimonials/${t.id}`, { delete: true }); loadSite(box); } } }, "Delete")))));
}

if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
