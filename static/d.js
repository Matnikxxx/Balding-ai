"use strict";
/* Milestone D pages: accuracy, outcome labels, backtests, owner operations + readiness.
   Uses $, el, api, S (app.js), ME, page, post, opId, fmtDate, err, stat (account.js). */

const OUTCOME = {
  UNVERIFIED: ["○", "Unverified", "dim"], WAITING: ["…", "Waiting for entry", "dim"], OPEN: ["◷", "Open", "warn-t"],
  WIN: ["✓", "Win", "ok"], LOSS: ["✗", "Loss", "bad"], EXPIRED: ["–", "Expired", "dim"],
  AMBIGUOUS: ["?", "Ambiguous", "warn-t"], INCOMPLETE_DATA: ["⚠", "Incomplete data", "warn-t"],
};
function outcomeChip(status, r) {
  const [ico, label, cls] = OUTCOME[status] || OUTCOME.UNVERIFIED;
  return el("span", { class: cls }, `${ico} ${label}${r != null && ["WIN", "LOSS", "EXPIRED"].includes(status) ? ` (${r > 0 ? "+" : ""}${r}R)` : ""}`);
}

/* ---------------- accuracy ---------------- */
function groupLine(name, g, min) {
  return el("tr", {}, el("td", {}, name), el("td", { class: "mono" }, `${g.wins}W / ${g.losses}L`),
    el("td", { class: "mono" }, g.win_rate == null ? `— (${g.resolved}/${min})` : `${g.win_rate}%`),
    el("td", { class: "mono dim" }, `${g.signals}`));
}
function accuracyBlock(a, title, minNote) {
  const g = a.all;
  return el("div", { class: "card" }, el("h3", {}, title),
    el("div", { class: "stats" }, stat("Signals", g.signals), stat("Wins / losses", `${g.wins} / ${g.losses}`),
      stat("Win rate", g.win_rate == null ? "—" : `${g.win_rate}%`), stat("Planned RR → realized", `${g.planned_rr ?? "—"} → ${g.realized_r ?? "—"}R`)),
    el("p", { class: "dim" }, `Win rate = wins ÷ (wins + losses) = ${g.wins} ÷ ${g.resolved}. ${minNote} Realized R from ${g.realized_r_count} filled signals (simulated, not rand).`),
    el("p", { class: "dim" }, Object.entries(g.counts).map(([k, v]) => `${OUTCOME[k][1]}: ${v}`).join(" · ")),
    Object.keys(a.by_market).length ? el("table", { class: "lv" }, el("tr", {}, el("th", {}, "Market"), el("th", {}, "Result"), el("th", {}, "Rate"), el("th", {}, "Signals")),
      ...Object.entries(a.by_market).map(([k, v]) => groupLine(k, v, a.min_resolved)),
      ...Object.entries(a.by_timeframe).map(([k, v]) => groupLine(k, v, a.min_resolved))) : null);
}
async function accuracyPage() {
  const pub = await api("/api/accuracy");
  const mine = ME ? await api("/api/accuracy/me").catch(() => null) : null;
  page("Accuracy",
    el("p", { class: "hint" }, "Each signal is checked against later prices from an independent, licensed data source, from the moment it was published. One setup uploaded by many people counts once. Demo charts, backtests and journal entries are never counted here."),
    pub.tracker_last_ok ? el("p", { class: "dim" }, `Last successful check: ${fmtDate(pub.tracker_last_ok)}`)
      : el("p", { class: "card warn" }, "No licensed market-data source is connected yet, so every signal stays UNVERIFIED and no win rate is shown."),
    accuracyBlock(pub, "All published signals", `Percentages appear after ${pub.min_resolved} resolved signals in a group.`),
    mine ? accuracyBlock(mine, "My signals", `Your percentages appear after ${mine.min_resolved} resolved signals.`) : null,
    mine && mine.best ? el("p", {}, `Best so far: ${mine.best.group} — ${mine.best.wins} wins of ${mine.best.resolved} resolved.`) : null,
    mine && mine.demo_excluded ? el("p", { class: "dim" }, `${mine.demo_excluded} of your signals came from demo charts and are not counted.`) : null,
    el("details", { class: "card small" }, el("summary", {}, el("b", {}, "How outcomes are decided")),
      el("p", {}, "The entry is a limit order at the signal's entry price. If the target is reached before the entry fills, it is not a win. If stop and target are touched inside the same candle and finer data cannot tell which came first, the result is AMBIGUOUS — never the favourable one. After 7 days an unfilled signal expires; an open one is marked at the last price. Missing data is shown as INCOMPLETE DATA, not as an expiry.")),
    ME ? el("a", { class: "btn", href: "#/journal" }, "My private journal") : null);
}

/* ---------------- backtests ---------------- */
async function backtestPage() {
  if (!S.meta) S.meta = await api("/api/markets");
  const info = await api("/api/backtests");
  const f = { market: "EURUSD", timeframe: "1H", days: 30, mtf: false };
  const out = el("div", { "aria-live": "polite" });
  const sel = el("select", { "aria-label": "Market", onchange: (e) => (f.market = e.target.value) },
    ...Object.values(S.meta.markets).flat().map(([k, n]) => el("option", { value: k, selected: k === f.market || null }, n)));
  const pills = (vals, key, fmt) => el("div", { class: "pills" }, ...vals.map((v) => el("button", { class: "chip", "aria-pressed": String(f[key] === v),
    onclick: (e) => { f[key] = v; e.currentTarget.parentNode.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b === e.currentTarget))); } }, fmt(v))));
  page("Backtest",
    el("p", { class: "hint" }, "Re-draws your chosen market's past charts candle by candle, reads each one with the same scanner, then checks what happened next. Results are simulated R, not rand profit."),
    info.source ? (info.demo ? el("p", { class: "card warn" }, "Demo mode: these backtests use FICTIONAL generated prices. Results are for trying the page only.") : el("p", { class: "dim" }, "Data: " + info.source))
      : el("p", { class: "card warn" }, "Backtesting is switched off: no licensed historical data source is connected."),
    el("label", { class: "field" }, el("span", {}, "Market"), sel),
    pills(S.meta.timeframes, "timeframe", (t) => t), pills(info.periods, "days", (d) => `${d} days`),
    el("label", { class: "switch" }, el("input", { type: "checkbox", onchange: (e) => (f.mtf = e.target.checked) }), el("span", {}, "Multi-Timeframe Confirmation")),
    el("button", { class: "big-btn", disabled: !info.source || null, onclick: () => btQuote(f, out) }, "Check data and price"),
    out,
    info.backtests.length ? el("h3", {}, "My last five reports") : null,
    ...info.backtests.map((b) => el("a", { class: "card row-card", href: `#/backtest/${b.id}` },
      el("div", {}, el("b", {}, `${b.market_name} · ${b.timeframe}${b.mtf ? " · MTF" : ""}`), el("div", { class: "dim" }, `${b.coverage.note || ""}`)),
      el("span", { class: b.status === "failed" ? "bad" : "dim" }, b.status === "done" ? "Open (free)" : b.status))));
}
async function btQuote(f, out) {
  try {
    const q = await post("/api/backtests/quote", f);
    if (!q.available) { out.replaceChildren(el("p", { class: "card warn" }, q.reason)); return; }
    const op = opId();  // one id per confirmation: a double tap cannot charge twice; a rerun is a new confirmation
    const go = el("button", { class: "big-btn", onclick: async () => {
      go.disabled = true; go.textContent = "Starting…";
      try { const r = await post("/api/backtests", { ...f, op_id: op }); location.hash = `#/backtest/${r.backtest_id}`; }
      catch (e) { go.disabled = false; go.textContent = "Confirm"; if (e.status === 402) location.hash = "#/pricing"; out.append(err(e)); }
    } }, q.free ? "Confirm — included" : `Confirm — pay ${q.price} credits`);
    out.replaceChildren(el("div", { class: "card" },
      el("p", {}, el("b", {}, q.label)), el("p", {}, q.coverage.note), el("p", { class: "dim" }, `Source: ${q.coverage.source}. Warm-up history: ${q.coverage.warmup} candles (not scored).`),
      q.mtf ? el("p", { class: "dim" }, "Multi-Timeframe on: the higher timeframe is rebuilt only from candles closed at each decision.") : null,
      el("p", { class: "dim" }, q.assumptions),
      el("p", {}, q.free ? "Included in your plan." : `Balance: ${q.balance} → ${q.balance - q.price}. Charged even if no signal is found; refunded if the run fails.`)),
      q.enough ? go : el("a", { class: "big-btn", href: "#/pricing" }, "Buy credits"));
  } catch (e) { out.replaceChildren(err(e)); }
}
function equityCurve(pts) {
  const W = 320, H = 140, pad = 6;
  const lo = Math.min(0, ...pts), hi = Math.max(0, ...pts), span = hi - lo || 1;
  const x = (i) => pad + (W - 2 * pad) * (pts.length > 1 ? i / (pts.length - 1) : 0);
  const y = (v) => H - pad - (H - 2 * pad) * (v - lo) / span;
  const s = document.createElementNS(NS, "svg");
  s.setAttribute("viewBox", `0 0 ${W} ${H}`); s.setAttribute("class", "curve"); s.setAttribute("role", "img");
  s.setAttribute("aria-label", `Cumulative R from 0 to ${pts[pts.length - 1]} over ${pts.length - 1} trades`);
  s.append(sv("line", { x1: pad, x2: W - pad, y1: y(0), y2: y(0), stroke: "#3a4556", "stroke-dasharray": "4 4" }));
  s.append(sv("polyline", { points: pts.map((v, i) => `${x(i)},${y(v)}`).join(" "), fill: "none", stroke: "#00bfff", "stroke-width": 2 }));
  return s;
}
async function backtestReport(id) {
  let b;
  try { b = await api(`/api/backtests/${id}`); } catch (e) { page("Backtest", err(e)); return; }
  const head = el("div", { class: "card" }, el("b", {}, `${b.market_name} · ${b.timeframe}${b.mtf ? " · MTF" : ""} · ${b.days} days requested`),
    el("p", { class: "dim" }, b.coverage.note), b.demo ? el("p", { class: "warn-t" }, "FICTIONAL demo data — not real prices.") : null,
    el("p", { class: "dim" }, b.refunded ? `${b.credits_charged} credits refunded.` : b.credits_charged ? `${b.credits_charged} credits charged.` : "Included — 0 credits."));
  if (b.status !== "done") {
    page("Backtest", head, el("div", { class: "card" }, el("b", { role: "status" }, b.status === "running" ? `Checking candle ${b.progress} of ${b.total}…` : `Stopped: ${b.error || "failed"}`),
      el("div", { class: "bar" }, el("i", { style: `width:${Math.round(100 * b.progress / Math.max(1, b.total))}%` })),
      b.status === "running" ? el("p", { class: "hint" }, "Keeps running if you close the app.") : null));
    if (b.status === "running") setTimeout(() => { if (location.hash === `#/backtest/${id}`) backtestReport(id); }, 2000);
    else refreshMe().catch(() => {});
    return;
  }
  const r = b.report;
  refreshMe().catch(() => {});
  page("Backtest report", head,
    el("div", { class: "stats" }, stat("Signals", r.signals), stat("Wins / losses", `${r.wins} / ${r.losses}`),
      stat("Win rate", r.win_rate == null ? "—" : `${r.win_rate}%`), stat("Cumulative R", r.realized_r)),
    el("p", { class: "dim" }, `Win rate from ${r.win_rate_denominator} resolved trades. Pending ${r.pending} · unfilled/expired ${r.unfilled_expired} · ambiguous ${r.ambiguous}. Average planned RR ${r.avg_planned_rr ?? "—"}, average realized ${r.avg_realized_r ?? "—"}R, max drawdown ${r.max_drawdown_r}R.`),
    el("div", { class: "card" }, el("h3", {}, "Equity curve (R, starts at 0)"), equityCurve(r.equity_curve)),
    el("p", { class: "dim" }, r.assumptions),
    el("div", { class: "card" }, el("h3", {}, "By confluence"), el("table", { class: "lv" },
      ...Object.entries(r.bands).map(([k, v]) => el("tr", {}, el("td", {}, k), el("td", { class: "mono" }, `${v.signals} signals · ${v.wins}W/${v.losses}L${v.win_rate != null ? ` · ${v.win_rate}%` : ""}`))))),
    el("div", { class: "card" }, el("h3", {}, "Trades"), r.trades.length ? el("table", { class: "lv" },
      ...r.trades.map((t) => el("tr", {}, el("td", {}, fmtDate(t.at), el("div", { class: "mono dim" }, `${t.direction} E ≈${t.entry} SL ≈${t.sl} TP ≈${t.tp}`)),
        el("td", {}, outcomeChip(t.status, t.r))))) : el("p", { class: "dim" }, "No signals in this period. A run with zero signals is a valid result.")),
    el("a", { class: "btn wide", href: "#/backtest" }, "New backtest (asks before charging)"));
}

/* ---------------- owner: operations + readiness ---------------- */
async function loadOps(box) {
  const o = await api("/api/admin/ops");
  const lim = el("input", { type: "number", min: 0, value: o.daily_limit, "aria-label": "Daily analyses limit" });
  const cost = el("input", { type: "number", min: 0, value: o.cpu_hour_cents, "aria-label": "Server cost per CPU hour in cents" });
  const save = async (b) => { try { await post("/api/admin/ops", b); loadOps(box); } catch (e) { alert(e.message); } };
  const u = (x) => `${x.scans} scans · ${x.batch_items} Scan All items · ${x.backtests} backtests (${x.backtest_bars} candles) · ${x.no_trade_or_retake} free results · ${x.failed} failed · ${x.cpu_seconds} CPU s · est. R${(x.est_cost_cents / 100).toFixed(2)}`;
  box.replaceChildren(
    el("div", { class: "card" + (o.paused ? " warn" : "") }, el("b", {}, o.paused ? "Customers are PAUSED" : "Running"),
      el("p", { class: "dim" }, "Pause stops new customer scans, Scan All and backtests. Nothing is charged while paused. You can still test."),
      el("button", { class: "btn " + (o.paused ? "ok-btn" : "bad-btn"), onclick: () => save({ paused: !o.paused }) }, o.paused ? "Resume" : "Pause now")),
    el("div", { class: "card" }, el("h3", {}, "Usage and processing cost"),
      el("p", {}, "Today: " + u(o.today)), el("p", {}, "7 days: " + u(o.week)),
      el("p", { class: "dim" }, o.metered_providers),
      el("label", { class: "field" }, el("span", {}, "Daily limit (analyses per day, 0 = none)"), lim),
      el("label", { class: "field" }, el("span", {}, "Your server cost per CPU hour (cents, for the estimate)"), cost),
      el("button", { class: "btn", onclick: () => save({ daily_limit: lim.value, cpu_hour_cents: cost.value }) }, "Save limits")),
    el("div", { class: "card" }, el("h3", {}, "Jobs"), el("p", {}, `Scans waiting/running: ${o.jobs.scans_waiting} · Scan All running: ${o.jobs.batches_running} · backtests running: ${o.jobs.backtests_running}`),
      el("p", {}, `Failures (7 days): Scan All ${o.failures.batches_failed_7d} · backtests ${o.failures.backtests_failed_7d}`),
      el("p", {}, `Backtests run: ${o.backtest_usage.total}` + (o.backtest_usage.top_users.length ? " · " + o.backtest_usage.top_users.map((t) => `${t.username} ${t.count}`).join(", ") : ""))),
    el("div", { class: "card" }, el("h3", {}, "Outcome tracking"),
      el("p", {}, o.data_source ? `Data: ${o.data_source}` : "No market-data source connected."),
      el("p", { class: "dim" }, `Last successful check: ${o.tracker.last_ok ? fmtDate(o.tracker.last_ok) : "never"} · ${o.tracker.hourly ? "hourly schedule on" : "no schedule"}${o.tracker.last_result && o.tracker.last_result.reason ? " · " + o.tracker.last_result.reason : ""}`),
      el("button", { class: "btn", onclick: async () => { const r = await post("/api/admin/tracker/catch-up"); alert(r.ok ? `Checked ${r.checked} signals.` : r.reason); loadOps(box); } }, "Catch up now")),
    accuracyBlock(o.performance, "Market / timeframe performance (real signals only)", `Rates shown after ${o.performance.min_resolved} resolved.`));
}
async function loadPrices(box) {
  const [p, mk] = await Promise.all([api("/api/admin/prices"), api("/api/markets")]);
  const market = el("select", { name: "market", "aria-label": "Market" },
    ...Object.values(mk.markets).flat().map(([k, n]) => el("option", { value: k }, n)));
  const f = el("form", { class: "card" }, el("h3", {}, "Import real prices"),
    el("p", { class: "dim" }, "Upload candles exported from MT5 (Symbols → Bars → Export) or HistData.com zip files (M1, Generic ASCII or MetaTrader format; "
      + "no need to unzip). You can pick several months at once; new months are added to that market's existing prices. Max 10 MB per upload. "
      + "Backtests then run on these real prices."),
    el("label", { class: "field" }, el("span", {}, "Market"), market),
    el("label", { class: "field" }, el("span", {}, "File's time zone: hours ahead of UTC. Leave blank for automatic (HistData −5, others 0). Your MT5 server: 2"),
      el("input", { type: "number", name: "tz", step: "0.5", placeholder: "automatic" })),
    el("label", { class: "field" }, el("span", {}, "Price files (.csv or .zip)"), el("input", { type: "file", name: "file", multiple: true, accept: ".csv,.txt,.zip,text/csv,application/zip", required: true })),
    el("button", { class: "btn", type: "submit" }, "Import"), el("p", { class: "hint", role: "status" }));
  f.onsubmit = async (ev) => {
    ev.preventDefault();
    f.lastChild.textContent = "Checking…";
    try {
      const r = await api("/api/admin/prices", { method: "POST", body: new FormData(f) });
      alert(`${r.market} now has ${r.candles} ${r.timeframe} candles: ${fmtDate(r.from)} to ${fmtDate(r.to)}.${r.merged ? " (added to existing prices)" : ""}`);
      loadPrices(box);
    } catch (e) { f.lastChild.textContent = e.message; }
  };
  box.replaceChildren(f, ...(p.files.length ? p.files.map((x) => el("div", { class: "card small row-card" },
    el("div", {}, el("b", {}, `${x.market} · ${x.timeframe}`), el("div", { class: "dim" }, `${x.candles} candles · ${fmtDate(x.from)} – ${fmtDate(x.to)} · ${x.file}`)),
    el("button", { class: "btn bad-btn", onclick: async () => {
      if (!confirm(`Remove ${x.market} prices?`)) return;
      try { await api(`/api/admin/prices/${x.market}`, { method: "DELETE" }); loadPrices(box); } catch (e) { alert(e.message); } } }, "Remove")))
    : [el("p", { class: "dim" }, "No price files yet. Backtests are off until you import one.")]));
}
async function loadReadiness(box) {
  const r = await api("/api/admin/readiness");
  const ico = { ok: ["✓", "ok"], warn: ["!", "warn-t"], blocked: ["✗", "bad"] };
  box.replaceChildren(el("p", { class: r.ready ? "ok" : "bad" }, el("b", {}, r.ready ? "Ready for real customers." : "Not ready for real customers yet.")),
    ...r.checks.map((c) => el("div", { class: "card small row-card" }, el("div", {}, el("b", {}, c.item), el("div", { class: "dim" }, c.detail)),
      el("b", { class: ico[c.status][1], "aria-label": c.status }, ico[c.status][0]))),
    el("p", { class: "dim" }, "Backups: python -m balding.manage backup (see README)."));
}
