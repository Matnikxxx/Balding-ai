"use strict";
const $ = (s) => document.querySelector(s);
const el = (tag, attrs = {}, ...kids) => {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") n.className = v; else if (k === "style") n.style.cssText = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else if (v !== false && v != null) n.setAttribute(k, v);
  }
  for (const k of kids.flat()) if (k != null) n.append(k.nodeType ? k : document.createTextNode(String(k)));
  return n;
};
const S = { pickFor: null, htf: null, blob: null, url: null, upload: null, market: null, tf: null, cat: null, keepMismatch: false,
            scanId: null, result: null, view: "annot", showPrices: false, active: null, meta: null };

function show(id) {
  document.querySelectorAll(".screen").forEach((s) => (s.hidden = s.id !== id));
  window.scrollTo({ top: 0 });
}

let CSRF = null;
async function api(path, opts = {}, retried = false) {
  const headers = { ...(opts.headers || {}) };
  if (opts.method && opts.method !== "GET") {
    // never queue a paid or account action while offline: fail now, nothing is sent or charged
    if (!navigator.onLine) throw Object.assign(new Error("You are offline. Nothing was sent and no credits were used."), { status: 0 });
    headers["X-CSRF-Token"] = CSRF || "";
  }
  const r = await fetch(path, { credentials: "same-origin", cache: "no-store", ...opts, headers });
  let body = null;
  try { body = await r.json(); } catch { /* non-json */ }
  if (body && body.csrf) CSRF = body.csrf;
  if (r.status === 401 && body && body.reauth && !retried) {  // owner action needs a fresh password
    const pw = prompt("Confirm your password to continue:");
    if (pw) {
      await api("/api/auth/reauth", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ password: pw }) });
      return api(path, opts, true);
    }
  }
  if (r.status === 403 && body && /session expired/i.test(body.error || "") && !retried) {
    await api("/api/me");
    return api(path, opts, true);
  }
  if (!r.ok) throw Object.assign(new Error((body && body.error) || `Request failed (${r.status})`), { status: r.status, body });
  return body;
}

/* ---------------- upload + preview + crop ---------------- */
$("#file").addEventListener("change", (e) => {
  const f = e.target.files[0];
  e.target.value = "";
  if (!f) return;
  if (!["image/png", "image/jpeg"].includes(f.type)) { alert("Please choose a PNG or JPEG screenshot."); return; }
  setPreview(f);
  show("s-preview");
});

function setPreview(blob) {
  if (S.url) URL.revokeObjectURL(S.url);
  S.blob = blob; S.url = URL.createObjectURL(blob);
  $("#preview-img").src = S.url;
  endCrop();
}

const box = $("#crop-box"), wrap = $("#crop-wrap");
let crop = null, drag = null;
$("#btn-crop").onclick = () => {
  crop = { x: 0.05, y: 0.05, w: 0.9, h: 0.9 };
  box.hidden = false; $("#btn-apply-crop").hidden = false; $("#btn-crop").hidden = true;
  drawCrop();
};
function endCrop() { crop = null; box.hidden = true; $("#btn-apply-crop").hidden = true; $("#btn-crop").hidden = false; }
function drawCrop() {
  Object.assign(box.style, { left: crop.x * 100 + "%", top: crop.y * 100 + "%", width: crop.w * 100 + "%", height: crop.h * 100 + "%" });
}
box.addEventListener("pointerdown", (e) => {
  const r = wrap.getBoundingClientRect();
  const h = e.target.classList.contains("h") ? [...e.target.classList].find((c) => c !== "h") : "move";
  drag = { h, sx: e.clientX, sy: e.clientY, r, c0: { ...crop } };
  box.setPointerCapture(e.pointerId);
  e.preventDefault();
});
box.addEventListener("pointermove", (e) => {
  if (!drag) return;
  const dx = (e.clientX - drag.sx) / drag.r.width, dy = (e.clientY - drag.sy) / drag.r.height, c = { ...drag.c0 };
  const min = 0.08;
  if (drag.h === "move") { c.x = Math.min(Math.max(0, c.x + dx), 1 - c.w); c.y = Math.min(Math.max(0, c.y + dy), 1 - c.h); }
  if (drag.h.includes("w")) { const nx = Math.min(Math.max(0, c.x + dx), c.x + c.w - min); c.w += c.x - nx; c.x = nx; }
  if (drag.h.includes("e")) c.w = Math.min(Math.max(min, c.w + dx), 1 - c.x);
  if (drag.h.includes("n")) { const ny = Math.min(Math.max(0, c.y + dy), c.y + c.h - min); c.h += c.y - ny; c.y = ny; }
  if (drag.h.includes("s")) c.h = Math.min(Math.max(min, c.h + dy), 1 - c.y);
  crop = c; drawCrop();
});
box.addEventListener("pointerup", () => (drag = null));
$("#btn-apply-crop").onclick = () => {
  const img = $("#preview-img");
  const W = img.naturalWidth, H = img.naturalHeight;
  const sx = Math.round(crop.x * W), sy = Math.round(crop.y * H), sw = Math.round(crop.w * W), sh = Math.round(crop.h * H);
  const cv = el("canvas", { width: sw, height: sh });
  cv.getContext("2d").drawImage(img, sx, sy, sw, sh, 0, 0, sw, sh); // full resolution, keeps wick detail
  cv.toBlob((b) => setPreview(b), "image/png");
};
$("#btn-cancel").onclick = () => {
  S.blob = null;
  if (S.pickFor === "htf") { S.pickFor = null; show("s-confirm"); } else show("s-upload");
};
$("#btn-continue").onclick = async () => {
  const b = $("#btn-continue");
  b.disabled = true; b.textContent = "Uploading…";
  try {
    const fd = new FormData();
    fd.append("image", S.blob, "chart.png");
    const up = await api("/api/uploads", { method: "POST", body: fd });
    if (S.pickFor === "htf") { S.htf = up; S.pickFor = null; renderConfirm(); show("s-confirm"); return; }
    S.upload = up; S.htf = null;
    await openConfirm();
  } catch (e) { alert(e.message || "Upload did not finish. Please try again."); }
  finally { b.disabled = false; b.textContent = "Continue"; }
};

/* ---------------- confirm market / timeframe ---------------- */
async function openConfirm() {
  if (!S.meta) S.meta = await api("/api/markets");
  const u = S.upload;
  S.market = u.detected_market; S.tf = u.detected_timeframe; S.keepMismatch = false;
  S.cat = Object.keys(S.meta.markets).find((c) => S.meta.markets[c].some(([k]) => k === S.market)) || "Forex";
  $("#detected").textContent = u.detected_market || u.detected_timeframe
    ? `Read from your screenshot: ${u.detected_market ? nameOf(u.detected_market) : "market not readable"} · ${u.detected_timeframe || "timeframe not readable"}. Tap to confirm or change.`
    : "Market and timeframe were not readable on the screenshot. Please choose them.";
  renderConfirm();
  show("s-confirm");
}
const nameOf = (k) => Object.values(S.meta.markets).flat().find(([m]) => m === k)?.[1] || k;
function renderConfirm() {
  const tabs = $("#cat-tabs"); tabs.replaceChildren();
  for (const c of Object.keys(S.meta.markets))
    tabs.append(el("button", { class: "chip", role: "tab", "aria-selected": String(c === S.cat), onclick: () => { S.cat = c; renderConfirm(); } }, c));
  const mb = $("#market-btns"); mb.replaceChildren();
  for (const [k, n] of S.meta.markets[S.cat])
    mb.append(el("button", { class: "chip", "aria-pressed": String(k === S.market), onclick: () => { S.market = k; S.keepMismatch = false; renderConfirm(); } },
      n, k === S.upload.detected_market ? el("span", { class: "det" }, "on chart") : null));
  const tp = $("#tf-pills"); tp.replaceChildren();
  for (const t of S.meta.timeframes)
    tp.append(el("button", { class: "chip", "aria-pressed": String(t === S.tf), onclick: () => { S.tf = t; S.keepMismatch = false; renderConfirm(); } },
      t, t === S.upload.detected_timeframe ? el("span", { class: "det" }, "on chart") : null));
  const u = S.upload, mm = [];
  if (u.detected_market && S.market && S.market !== u.detected_market) mm.push(`The chart shows ${nameOf(u.detected_market)}, but you chose ${nameOf(S.market)}.`);
  if (u.detected_timeframe && S.tf && S.tf !== u.detected_timeframe) mm.push(`The chart shows ${u.detected_timeframe}, but you chose ${S.tf}.`);
  const m = $("#mismatch");
  m.hidden = !mm.length;
  if (mm.length) {
    m.replaceChildren(el("div", {}, mm.join(" ")), el("div", { class: "row" },
      el("button", { class: "btn", onclick: () => { S.market = u.detected_market || S.market; S.tf = u.detected_timeframe || S.tf; renderConfirm(); } }, "Use what the chart shows"),
      el("button", { class: "btn ghost", "aria-pressed": String(S.keepMismatch), onclick: () => { S.keepMismatch = true; renderConfirm(); } },
        S.keepMismatch ? "✓ Keeping my choice" : "Keep my choice")));
  }
  $("#btn-analyze").disabled = !(S.market && S.tf) || (mm.length > 0 && !S.keepMismatch);
  renderMtfStep();
}

/* Multi-Timeframe: optional second screenshot of the higher timeframe, through the same preview/crop screen */
function renderMtfStep() {
  const box = $("#mtf-step");
  const need = S.meta.htf[S.tf];
  box.hidden = !(typeof ME !== "undefined" && ME && ME.mtf_enabled);
  if (box.hidden) return;
  if (!need) { box.replaceChildren(el("b", {}, "Multi-Timeframe: "), "not applicable for daily charts."); S.htf = null; return; }
  const h = S.htf, warn = [];
  if (h && h.detected_market && S.market && h.detected_market !== S.market) warn.push(`it shows ${nameOf(h.detected_market)}`);
  if (h && h.detected_timeframe && h.detected_timeframe !== need) warn.push(`it shows ${h.detected_timeframe}, not ${need}`);
  box.replaceChildren(
    el("b", {}, `Multi-Timeframe: add your ${need} screenshot`),
    el("p", { class: "dim" }, `Same market, taken now (within 15 minutes of the first). The ${need} structure adds +10 if it agrees or −10 if it conflicts. Without it the check shows NOT VERIFIED.`),
    h ? el("p", { class: warn.length ? "bad" : "ok" }, warn.length ? `Second screenshot added, but ${warn.join(" and ")}. It will show NOT VERIFIED.` : `✓ ${need} screenshot added.`) : null,
    el("div", { class: "row" },
      el("label", { class: "btn", for: "file", onclick: () => { S.pickFor = "htf"; } }, h ? "Replace second screenshot" : `Add ${need} screenshot`),
      h ? el("button", { class: "btn ghost", onclick: () => { S.htf = null; renderConfirm(); } }, "Remove") : null));
}
$("#btn-back").onclick = () => show("s-preview");
$("#btn-analyze").onclick = async () => {
  try {
    const r = await api("/api/scans", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ upload_id: S.upload.upload_id, market: S.market, timeframe: S.tf, confirm_mismatch: S.keepMismatch,
        htf_upload_id: S.htf && S.meta.htf[S.tf] ? S.htf.upload_id : null }) });
    follow(r.scan_id);
  } catch (e) {
    if (e.status === 402) { alert("Buy credits to scan."); location.hash = "#/pricing"; } else alert(e.message);
  }
};

/* ---------------- progress (real server stages) ---------------- */
async function follow(id) {
  S.scanId = id; localStorage.setItem("lastScan", id);
  show("s-progress"); $("#stage").textContent = "Queued";
  for (;;) {
    let s;
    try { s = await api(`/api/scans/${id}`); }
    catch (e) { $("#stage").textContent = "Connection lost — retrying…"; await sleep(2000); continue; }
    if (s.status === "done" || s.status === "failed") return renderResult(s);
    $("#stage").textContent = s.stage || "Queued";
    await sleep(700);
  }
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/* ---------------- result ---------------- */
function renderResult(s) {
  S.result = s; S.active = null; S.view = "annot"; S.showPrices = false;
  const r = s.result || {};
  const d = s.status === "failed" ? "FAILED" : r.decision;
  const head = $("#res-head"), body = $("#res-body");
  head.replaceChildren(); body.replaceChildren();
  const badges = {
    LONG: ["b-long", "▲ LONG"], SHORT: ["b-short", "▼ SHORT"], NO_TRADE: ["b-none", "■ NO TRADE"],
    RETAKE: ["b-retake", "↻ RETAKE SCREENSHOT"], UNSUPPORTED: ["b-retake", "↻ RETAKE SCREENSHOT"],
    MISMATCH: ["b-retake", "? CHECK MARKET"], FAILED: ["b-fail", "⚠ ANALYSIS UNAVAILABLE"],
  };
  const [cls, txt] = badges[d] || badges.FAILED;
  head.append(el("div", { class: `badge ${cls}` }, txt));
  head.append(el("div", { class: "meta" }, `${r.market_name || s.market} · ${s.timeframe} · Chart time: ${r.chart_time || "not verified"} · Uploaded ${new Date(s.uploaded_at).toLocaleString()}`));
  const hasImage = !!r.image;
  $("#stage-box").hidden = !hasImage; document.querySelector(".viewer-tools").hidden = !hasImage;
  $("#prices-panel").hidden = true;
  if (hasImage) {
    $("#res-img").src = `/api/uploads/${s.upload_id}/image`;
    $("#ov").setAttribute("viewBox", `0 0 ${r.image.w} ${r.image.h}`);
  }
  setToggles();

  if (r.mtf) body.append(mtfSection(r, s));
  if (d === "LONG" || d === "SHORT") renderSignal(r, body);
  else if (d === "NO_TRADE") renderNoTrade(r, body);
  else if (d === "RETAKE" || d === "UNSUPPORTED") {
    body.append(el("div", { class: "card" }, el("div", { class: "fix" }, r.fix), r.detail ? el("p", { class: "hint" }, "What the reader found: " + r.detail) : null,
      el("p", {}, "No levels or direction were invented. Credits used: 0.")));
    if (r.reading) { renderPricesTable(r); $("#prices-panel").hidden = false; }
  } else if (d === "MISMATCH") {
    body.append(el("div", { class: "card warn" }, r.fix, el("p", {}, "Nothing was analysed. Credits used: 0.")));
  } else {
    body.append(el("div", { class: "card" }, el("p", {}, "The analysis did not finish (upload, reader, storage or analysis step). This is a technical problem, not a NO TRADE result."),
      el("p", { class: "hint" }, s.error || ""), el("p", {}, "Credits used: 0."),
      el("button", { class: "big-btn", onclick: retry }, "Retry")));
  }
  show("s-result");
  draw();
  if (window.refreshMe) window.refreshMe();
}

async function retry() {
  const r = await api(`/api/scans/${S.scanId}/retry`, { method: "POST" });
  follow(r.scan_id);
}

function priceBox(k, v, c) { return el("div", { class: `price ${c}` }, el("div", { class: "k" }, k), el("div", { class: "v" }, v)); }

function renderSignal(r, body) {
  body.append(el("div", { class: "prices" },
    priceBox("Entry", "≈" + r.entry, "e"), priceBox("Stop loss", "≈" + r.sl, "s"), priceBox("Take profit", "≈" + r.tp, "t"),
    priceBox("Risk : reward", r.rr.toFixed(2) + "R", "")));
  body.append(el("div", { class: "card" },
    el("div", { class: "row", style: "justify-content:space-between;margin:0" }, el("b", {}, `${r.score}/100 confluence`), el("span", { class: "dim" }, `RR range with reading error ${r.rr_range[0]}–${r.rr_range[1]}`)),
    el("div", { class: "bar", role: "img", "aria-label": `${r.score} out of 100 confluence` }, el("i", { style: `width:${r.score}%` })),
    el("p", { class: "dim", style: "font-size:13px" }, r.score_items.map(([n, p]) => `${n} +${p}`).join(" · ")),
    el("h3", {}, "Why this signal?"), el("p", {}, r.why),
    el("p", { class: "dim", style: "font-size:13px" }, `Stop from the ${r.sl_source}. Prices marked ≈ are estimated between printed labels (${r.reading.price_uncertainty}). Session timing: ${r.session}.`)));
  body.append(evidenceList(r.evidence, "Show Me Why — tap to highlight"));
  body.append(structureList(r));
  const cr = S.result;
  if (cr.outcome) body.append(el("div", { class: "card small" }, el("b", {}, "Tracked outcome: "), outcomeChip(cr.outcome, cr.realized_r),
    cr.outcome_reason ? el("p", { class: "dim" }, cr.outcome_reason) : null, el("a", { href: "#/accuracy" }, "How outcomes are checked")));
  body.append(el("div", { class: "card small" }, cr.batch_id ? "Included in Scan All batch (5 credits for all 18 markets)."
    : `Credits used: ${cr.credits_used}${cr.credits_used ? "" : cr.billed ? " (not charged)" : " (Owner/Unlimited: included)"}.`,
    el("div", { class: "row" }, el("button", { class: "btn", onclick: logTrade }, "Log This Trade"),
      cr.batch_id ? el("a", { class: "btn ghost", href: `#/batch/${cr.batch_id}` }, "Back to batch") : null)));
  body.append(calculator(cr));
}

async function logTrade() {
  try { await api("/api/journal", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ scan_id: S.scanId }) }); location.hash = "#/journal"; }
  catch (e) { alert(e.message); }
}

function calculator(s) {
  const out = el("div", { "aria-live": "polite" });
  const f = (label, name, ph) => el("label", { class: "field" }, el("span", {}, label), el("input", { name, inputmode: "decimal", placeholder: ph, autocomplete: "off" }));
  const quote = { EURUSD: "USD", GBPUSD: "USD", AUDUSD: "USD", USDJPY: "JPY", GBPJPY: "JPY", USDCAD: "CAD" }[s.market];
  const form = el("form", { class: "form", onsubmit: async (e) => {
    e.preventDefault();
    const v = Object.fromEntries(new FormData(form));
    try {
      const r = await api("/api/calc", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ scan_id: s.id, balance: v.balance, risk_pct: v.risk_pct, rate: v.rate }) });
      out.replaceChildren(!r.available ? el("p", { class: "bad" }, r.message) : el("div", {},
        el("p", {}, `Risk: R${r.risk_zar.toFixed(2)} · stop ≈${r.stop_pips} pips`),
        r.needs_rate ? el("p", { class: "bad" }, r.message) : el("div", {},
          el("p", { class: "mono" }, `Size ≈ ${r.lots.toFixed(2)} lot (${r.units.toLocaleString()} units, rounded down)`),
          el("p", {}, `Estimated loss at stop ≈ R${r.est_loss_zar.toFixed(2)} · estimated gain at target ≈ R${r.est_gain_zar.toFixed(2)}`),
          r.message ? el("p", { class: "bad" }, r.message) : null),
        el("p", { class: "dim" }, r.note)));
    } catch (er) { out.replaceChildren(el("p", { class: "bad" }, er.message)); }
  } },
    f("Account balance (ZAR)", "balance", "10000"), f("Risk per trade (%)", "risk_pct", "1"),
    quote ? f(`${quote}→ZAR rate (from your broker)`, "rate", quote === "JPY" ? "0.12" : "18.50") : null,
    el("button", { class: "btn wide" }, "Calculate"));
  return el("details", { class: "card" }, el("summary", { class: "btn" }, "Position size calculator"),
    quote ? form : el("p", {}, "Position size unavailable for this instrument."),
    quote ? el("p", { class: "dim" }, "Spot FX only: 1 lot = 100,000 units, 0.01-lot steps. Enter the conversion rate your broker shows; this app does not fetch prices.") : el("p", { class: "dim" }, "Contract sizes for metals, crypto, indices and oil differ by broker, so no size is guessed."),
    out);
}

function mtfSection(r, s) {
  const m = r.mtf;
  const cls = { CONFIRMED: "ok", CONFLICT: "bad", NEUTRAL: "dim", NOT_VERIFIED: "warn-t", NOT_APPLICABLE: "dim", INFO: "dim" }[m.status] || "dim";
  const label = { CONFIRMED: "✓ HTF CONFIRMED", CONFLICT: "✗ HTF CONFLICT", NEUTRAL: "– HTF NEUTRAL", NOT_VERIFIED: "? NOT VERIFIED", NOT_APPLICABLE: "Not applicable", INFO: "Higher timeframe" }[m.status];
  const card = el("div", { class: "card" }, el("h3", {}, "Multi-Timeframe Confirmation"),
    el("div", { class: "mtf-row" },
      el("div", {}, el("div", { class: "dim" }, `Primary ${m.primary_tf}`), el("b", {}, r.decision.replace("_", " "))),
      el("div", {}, el("div", { class: "dim" }, `Higher ${m.htf_tf || "—"}`), el("b", {}, m.htf_bias || "—"))),
    el("p", { class: cls }, el("b", {}, label), m.adjustment ? ` (${m.adjustment > 0 ? "+" : ""}${m.adjustment} confluence)` : ""),
    el("p", {}, m.reason));
  if (m.htf_image && m.upload_id) {
    const svg = document.createElementNS(NS, "svg");
    svg.setAttribute("viewBox", `0 0 ${m.htf_image.w} ${m.htf_image.h}`); svg.setAttribute("preserveAspectRatio", "none"); svg.setAttribute("aria-hidden", "true");
    const fs = Math.max(11, m.htf_image.w / 75), base = { "vector-effect": "non-scaling-stroke" };
    for (const sh of (m.htf_break && m.htf_break.shapes) || []) svg.append(highlight(sh, fs, base));
    card.append(el("div", { class: "stage" }, el("img", { src: `/api/uploads/${m.upload_id}/image`, alt: `Your ${m.htf_tf} screenshot with the last structure break marked` }), svg));
  }
  return card;
}

function renderNoTrade(r, body) {
  body.append(el("div", { class: "card" },
    el("div", { class: "row", style: "margin:0" }, el("b", {}, "Bias: "), el("span", {}, r.bias)),
    el("h3", {}, "Why no trade"), ...r.why_no_trade.map((t) => el("p", {}, t)),
    el("h3", {}, "What to wait for next"), ...r.wait_for.map((t) => el("p", {}, t)),
    r.rr_note ? el("p", { class: "mono" }, `Actual RR ${r.rr_note.rr}R · nearest target ${r.rr_note.target}`) : null,
    el("p", { class: "dim" }, "No credit deducted.")));
  body.append(evidenceList(r.evidence, "Key levels — tap to highlight"));
  body.append(structureList(r));
}

function evidenceList(items, title) {
  const wrapEl = el("div", { class: "card" }, el("h3", {}, title));
  const ul = el("ul", { class: "ev-list" });
  items.forEach((e, n) => ul.append(el("li", {}, el("button", {
    class: "ev", "aria-pressed": "false", "data-id": e.id,
    onclick: (ev) => {
      S.active = S.active === e ? null : e;
      document.querySelectorAll(".ev").forEach((b) => b.setAttribute("aria-pressed", String(S.active && b === ev.currentTarget)));
      if (S.view === "orig") { S.view = "annot"; setToggles(); }
      draw();
      $("#stage-box").scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "center" });
    } }, el("span", { class: "n" }, n + 1), el("span", {}, el("b", {}, e.label), el("span", { class: "t" }, e.text))))));
  wrapEl.append(ul);
  return wrapEl;
}

function structureList(r) {
  if (!r.structure || !r.structure.length) return el("div", { class: "card small" }, "Structure breaks found: none (no completed candle closed beyond a confirmed swing).");
  const items = r.structure.map((s, i) => ({ id: "st" + i, label: `${s.type} ${s.dir === "bull" ? "▲ bullish" : "▼ bearish"}`,
    text: `Candle #${s.candle} closed at ≈${s.close}, ${s.dir === "bull" ? "above" : "below"} the swing at ≈${s.swing_price}.`, shapes: s.shapes }));
  return evidenceList(items, "Every structure break — which candle confirmed it");
}

function renderPricesTable(r) {
  const p = $("#prices-panel");
  const rd = r.reading;
  const tb = el("table", { class: "lbl-tbl" });
  for (const l of rd.labels) {
    const why = l.used ? el("span", { class: "ok" }, `✓ used (off by ${Math.abs(l.residual_px)} px)`)
      : el("span", { class: l.kind === "rejected" ? "bad" : "dim" }, { badge: "ignored: floating price badge", timer: "ignored: countdown timer", rejected: "rejected: does not fit the scale", unreadable: "unreadable", percent: "percentage label" }[l.kind] || l.kind);
    tb.append(el("tr", {}, el("td", { class: "mono" }, l.text || "—"), el("td", {}, why)));
  }
  const c = rd.calibration || {};
  p.replaceChildren(el("div", {}, el("b", {}, "Prices read from the right-hand axis"),
    el("p", { class: "dim" }, rd.calibration ? `${c.labels_used} printed labels map pixels to prices (fit error ${c.rms_px} px). One pixel ≈ ${c.price_per_px.toPrecision(2)}. Estimated prices carry ${rd.price_uncertainty}. ${rd.candles_read} candles read; the last one is treated as still forming.` : ""),
    tb, rd.direction_method ? el("p", { class: "dim" }, "Candle direction: " + rd.direction_method) : null,
    ...(rd.warnings || []).map((w) => el("p", { class: "dim" }, w))));
}

/* ---------------- viewer toggles ---------------- */
function setToggles() {
  $("#t-annot").setAttribute("aria-pressed", String(S.view === "annot"));
  $("#t-orig").setAttribute("aria-pressed", String(S.view === "orig"));
  $("#t-prices").setAttribute("aria-pressed", String(S.showPrices));
}
$("#t-annot").onclick = () => { S.view = "annot"; setToggles(); draw(); };
$("#t-orig").onclick = () => { S.view = "orig"; S.showPrices = false; setToggles(); draw(); $("#prices-panel").hidden = true; };
$("#t-prices").onclick = () => {
  S.showPrices = !S.showPrices; setToggles();
  if (S.showPrices) { renderPricesTable(S.result.result); }
  $("#prices-panel").hidden = !S.showPrices; draw();
};
$("#t-full").onclick = () => {
  const fs = $("#fs"), sc = $("#fs-scroll");
  sc.replaceChildren($("#stage-box"));
  fs.hidden = false; zoom(1);
};
document.querySelectorAll("[data-zoom]").forEach((b) => (b.onclick = () => zoom(+b.dataset.zoom)));
function zoom(z) { $("#stage-box").style.width = z * 100 + "%"; }
$("#fs-close").onclick = () => {
  const sb = $("#stage-box"); sb.style.width = "";
  document.querySelector(".viewer-tools").after(sb);
  $("#fs").hidden = true;
};
$("#btn-again").onclick = () => { localStorage.removeItem("lastScan"); location.hash = "#/"; show("s-upload"); };

/* ---------------- SVG overlay (image pixel coordinates) ---------------- */
const NS = "http://www.w3.org/2000/svg";
function sv(tag, a, text) { const n = document.createElementNS(NS, tag); for (const k in a) n.setAttribute(k, a[k]); if (text != null) n.textContent = text; return n; }

function draw() {
  const ov = $("#ov"); ov.replaceChildren();
  const r = S.result && S.result.result;
  if (!r || !r.image) return;
  const W = r.image.w, fs = Math.max(11, W / 75), base = { "vector-effect": "non-scaling-stroke" };
  const lbl = (x, y, t, fill) => {
    const g = sv("g", {});
    const tw = t.length * fs * 0.62 + 10;
    g.append(sv("rect", { x: x - tw, y: y - fs * 0.75, width: tw, height: fs * 1.5, rx: 4, fill: "rgba(5,7,15,.85)", stroke: fill, ...base }));
    g.append(sv("text", { x: x - 5, y: y + fs * 0.35, "text-anchor": "end", "font-size": fs, "font-family": "monospace", fill }, t));
    return g;
  };
  if (S.view === "annot") {
    const zoneFill = (z) => z.kind === "OB" ? (z.dir === "bull" ? "rgba(0,255,136,.14)" : "rgba(255,68,102,.14)") : (z.dir === "bull" ? "rgba(0,191,255,.16)" : "rgba(255,215,0,.16)");
    for (const z of r.zones || []) ov.append(sv("rect", { x: z.x0, y: Math.min(z.y0, z.y1), width: z.x1 - z.x0, height: Math.abs(z.y1 - z.y0), fill: zoneFill(z), stroke: zoneFill(z).replace(/[\d.]+\)$/, ".6)"), ...base }));
    const tl = r.trade_lines;
    if (tl) {
      const w = tl.x1 - tl.x0;
      ov.append(sv("rect", { x: tl.x0, y: Math.min(tl.entry, tl.sl), width: w, height: Math.abs(tl.sl - tl.entry), fill: "rgba(255,68,102,.16)" }));
      ov.append(sv("rect", { x: tl.x0, y: Math.min(tl.entry, tl.tp), width: w, height: Math.abs(tl.tp - tl.entry), fill: "rgba(0,255,136,.13)" }));
      ov.append(sv("line", { x1: tl.x0, x2: tl.x1, y1: tl.entry, y2: tl.entry, stroke: "#fff", "stroke-width": 2, "stroke-dasharray": "8 5", ...base }));
      ov.append(sv("line", { x1: tl.x0, x2: tl.x1, y1: tl.sl, y2: tl.sl, stroke: "#ff4466", "stroke-width": 2, "stroke-dasharray": "2 4", ...base }));
      ov.append(sv("line", { x1: tl.x0, x2: tl.x1, y1: tl.tp, y2: tl.tp, stroke: "#00ff88", "stroke-width": 2, "stroke-dasharray": "2 4", ...base }));
      ov.append(lbl(tl.x1 - 2, tl.entry, `Entry ≈${r.entry}`, "#fff"));
      ov.append(lbl(tl.x1 - 2, tl.sl, `SL ≈${r.sl}`, "#ff4466"));
      ov.append(lbl(tl.x1 - 2, tl.tp, `TP ≈${r.tp}`, "#00ff88"));
    }
    for (const s of r.structure || []) {
      const [sw, , hl] = s.shapes;
      ov.append(sv("line", { x1: hl.x0, x2: hl.x1, y1: hl.y, y2: hl.y, stroke: s.dir === "bull" ? "#00ff88" : "#ff4466", "stroke-width": 1.5, "stroke-dasharray": "5 4", opacity: 0.8, ...base }));
      ov.append(sv("text", { x: (hl.x0 + hl.x1) / 2, y: hl.y + (s.dir === "bull" ? -fs * 0.4 : fs * 1.1), "text-anchor": "middle", "font-size": fs, "font-weight": 700, fill: s.dir === "bull" ? "#00ff88" : "#ff4466" }, s.type));
    }
    const lc = r.reading && r.reading.last_candle;
    if (lc) ov.append(sv("text", { x: (lc.x0 + lc.x1) / 2, y: lc.y0 - 6, "text-anchor": "middle", "font-size": fs * 0.8, fill: "#9aa6b8" }, "forming"));
  }
  if (S.view === "annot" && S.active) for (const sh of S.active.shapes) ov.append(highlight(sh, fs, base));
  if (S.showPrices && r.reading) {
    for (const l of r.reading.labels) {
      const [x0, y0, x1, y1] = l.bbox;
      const col = l.used ? "#00ff88" : l.kind === "rejected" ? "#ff4466" : "#ffd700";
      ov.append(sv("rect", { x: x0 - 3, y: y0 - 3, width: x1 - x0 + 6, height: y1 - y0 + 6, fill: "none", stroke: col, "stroke-width": 2, "stroke-dasharray": l.used ? "" : "4 3", ...base }));
      ov.append(sv("text", { x: x0 - 6, y: (y0 + y1) / 2 + fs * 0.35, "text-anchor": "end", "font-size": fs * 0.85, fill: col, "font-weight": 700 },
        l.used ? `read ${l.text}` : ({ badge: "ignored badge", timer: "ignored timer", rejected: "rejected" }[l.kind] || "unread")));
    }
  }
}

function highlight(sh, fs, base) {
  const g = sv("g", {}), gold = "#ffd700";
  if (sh.t === "candle") {
    g.append(sv("rect", { x: sh.x0, y: sh.y0, width: sh.x1 - sh.x0, height: sh.y1 - sh.y0, fill: "rgba(255,215,0,.12)", stroke: gold, "stroke-width": 2.5, rx: 3, ...base }));
    g.append(sv("text", { x: (sh.x0 + sh.x1) / 2, y: sh.y1 + fs * 1.2, "text-anchor": "middle", "font-size": fs, "font-weight": 800, fill: gold }, `#${sh.i + 1}`));
  } else if (sh.t === "swing") {
    g.append(sv("circle", { cx: sh.cx, cy: sh.cy, r: fs * 0.9, fill: "none", stroke: gold, "stroke-width": 2.5, ...base }));
    g.append(sv("text", { x: sh.cx, y: sh.cy - fs * 1.2, "text-anchor": "middle", "font-size": fs, "font-weight": 800, fill: gold }, `swing ≈${sh.price}`));
  } else if (sh.t === "hline") {
    g.append(sv("line", { x1: sh.x0, x2: sh.x1, y1: sh.y, y2: sh.y, stroke: gold, "stroke-width": 2, "stroke-dasharray": sh.style === "eq" ? "10 6" : "", ...base }));
    if (sh.price) g.append(sv("text", { x: sh.x1 - 4, y: sh.y - 5, "text-anchor": "end", "font-size": fs * 0.9, fill: gold }, "≈" + sh.price));
  } else if (sh.t === "zone") {
    g.append(sv("rect", { x: sh.x0, y: Math.min(sh.y0, sh.y1), width: sh.x1 - sh.x0, height: Math.abs(sh.y1 - sh.y0), fill: "rgba(255,215,0,.18)", stroke: gold, "stroke-width": 2, ...base }));
  }
  return g;
}

/* ---------------- resume after refresh (called by account.js once logged in) ---------------- */
async function resumeLast() {
  const id = localStorage.getItem("lastScan");
  if (!id) return;
  try {
    const s = await api(`/api/scans/${id}`);
    if (s.status === "queued" || s.status === "running") return follow(id);
    const c = $("#resume");
    c.hidden = false;
    c.replaceChildren("Your last result is saved. ", el("button", { class: "btn", onclick: () => { S.scanId = id; renderResult(s); } }, "Open last result"));
  } catch { localStorage.removeItem("lastScan"); }
}
