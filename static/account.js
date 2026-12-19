"use strict";
/* Accounts, wallet, payments, referrals and the owner dashboard. Uses $, el, api, show, S from app.js. */
const P = $("#s-page");
let ME = null;
const fmtDate = (iso) => iso ? new Date(iso).toLocaleString() : "—";
const post = (path, body) => api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
const opId = () => (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random()).replace(/-/g, "").slice(0, 24);

async function refreshMe() {
  const r = await api("/api/me");
  ME = r.user;
  renderTop();
  return ME;
}
window.refreshMe = refreshMe;

function renderTop() {
  const bal = $("#bal"), bell = $("#bell"), nav = $("#bottom-nav"), notice = $("#notice");
  bal.hidden = bell.hidden = nav.hidden = !ME;
  $("#nav-admin").hidden = !(ME && ME.is_owner);
  notice.hidden = true;
  if (!ME) return;
  bal.textContent = ME.is_owner ? "Owner — Unlimited" : ME.unlimited_active
    ? `Unlimited · ${ME.credits} cr` : `${ME.credits} credit${ME.credits === 1 ? "" : "s"}`;
  if (!ME.scans_free) {  // owner and active Unlimited never see these
    const dismissed = sessionStorage.getItem("lowDismissed") === String(ME.credits);
    let msg = null, dismissible = false;
    if (ME.credits === 0) msg = "Buy credits to scan.";
    else if (ME.credits === 1) msg = "Last credit.";
    else if (ME.credits <= 3 && !dismissed) { msg = `Low credits: ${ME.credits} left.`; dismissible = true; }
    if (msg) {
      notice.hidden = false;
      notice.replaceChildren(...[el("span", {}, msg), el("a", { class: "btn", href: "#/pricing" }, "Buy credits"),
        dismissible ? el("button", { class: "btn ghost", "aria-label": "Dismiss", onclick: () => { sessionStorage.setItem("lowDismissed", String(ME.credits)); renderTop(); } }, "✕") : null].filter(Boolean));
    }
  }
  api("/api/notifications").then((n) => {
    const b = $("#bell-n");
    b.hidden = !n.unread;
    b.textContent = n.unread;
  }).catch(() => {});
}

function page(title, ...kids) {
  P.replaceChildren(el("h2", {}, title), ...kids.filter((k) => k != null));
  show("s-page");
}
function setNav(name) {
  document.querySelectorAll("[data-nav]").forEach((a) => a.setAttribute("aria-current", a.dataset.nav === name ? "page" : "false"));
}
function needLogin() {
  if (ME) return false;
  location.hash = "#/login";
  return true;
}
const err = (e) => el("p", { class: "bad", role: "alert" }, e.message || String(e));

/* ---------------- router ---------------- */
async function route() {
  const path = location.pathname.replace(/^\//, "");  // /about, /faq, /journal… are the same app
  const h = location.hash || (path ? `#/${path}` : "#/");
  if (h.startsWith("#reset=")) return authPage("reset", h.slice(7));
  const [, name, arg] = h.match(/^#\/?([a-z-]*)\/?(.*)$/) || [];
  setNav(name || "home");
  try {
    switch (name || "") {
      case "": if (!ME) { show("s-landing"); return landing(); } dashboard(); show("s-upload"); return resumeLast();
      case "about": return aboutPage();
      case "faq": return faqPage();
      case "journal": return needLogin() || journalPage();
      case "accuracy": return accuracyPage();
      case "scan-all": return needLogin() || scanAll();
      case "batch": return needLogin() || batchPage(arg);
      case "backtest": return needLogin() || (arg ? backtestReport(arg) : backtestPage());
      case "login": case "register": case "forgot": return authPage(name);
      case "pricing": return pricing();
      case "checkout": return needLogin() || checkout(+arg);
      case "orders": return needLogin() || orders();
      case "notifications": return needLogin() || notifications();
      case "referrals": return needLogin() || referrals();
      case "profile": return needLogin() || profile();
      case "history": return needLogin() || historyPage();
      case "scan": return needLogin() || openScan(arg);
      case "admin": return needLogin() || admin();
      default: location.hash = "#/";
    }
  } catch (e) { page("Something went wrong", err(e)); }
}
window.addEventListener("hashchange", route);

/* ---------------- auth ---------------- */
function field(label, name, type = "text", extra = {}) {
  return el("label", { class: "field" }, el("span", {}, label), el("input", { name, type, required: true, ...extra }));
}
function authPage(kind, token) {
  const f = $("#auth-form"), msg = $("#auth-msg"), links = $("#auth-links");
  msg.textContent = ""; links.replaceChildren();
  const titles = { login: "Log in", register: "Create account", forgot: "Reset password", reset: "Choose a new password" };
  $("#auth-title").textContent = titles[kind];
  const btn = el("button", { class: "big-btn", type: "submit" }, titles[kind]);
  if (kind === "login") {
    f.replaceChildren(field("Email or username", "login", "text", { autocomplete: "username" }), field("Password", "password", "password", { autocomplete: "current-password" }), btn);
    links.append(el("a", { class: "btn ghost", href: "#/register" }, "Create account"), el("a", { class: "btn ghost", href: "#/forgot" }, "Forgot password?"));
  } else if (kind === "register") {
    f.replaceChildren(field("Email", "email", "email", { autocomplete: "email" }), field("Username", "username", "text", { autocomplete: "username", pattern: "[A-Za-z0-9_]{3,32}" }),
      field("Password (10+ characters)", "password", "password", { autocomplete: "new-password", minlength: 10 }), btn,
      el("p", { class: "hint" }, "New accounts start with 0 credits."));
    links.append(el("a", { class: "btn ghost", href: "#/login" }, "I have an account"));
  } else if (kind === "forgot") {
    f.replaceChildren(field("Email", "email", "email"), btn);
  } else {
    f.replaceChildren(field("New password (10+ characters)", "password", "password", { autocomplete: "new-password", minlength: 10 }), btn);
  }
  f.onsubmit = async (ev) => {
    ev.preventDefault();
    const d = Object.fromEntries(new FormData(f));
    btn.disabled = true;
    try {
      if (kind === "login") await post("/api/auth/login", d);
      if (kind === "register") await post("/api/auth/register", { ...d, ref: localStorage.getItem("ref") || "" });
      if (kind === "forgot") {
        const r = await post("/api/auth/forgot", d);
        msg.replaceChildren(el("span", {}, r.message, r.demo_reset_link ? el("div", {}, el("a", { href: r.demo_reset_link }, "Demo reset link")) : null));
        return;
      }
      if (kind === "reset") {
        await post("/api/auth/reset", { token, password: d.password });
        msg.textContent = "Password changed. Please log in.";
        location.hash = "#/login";
        return;
      }
      await refreshMe();
      location.hash = "#/";
    } catch (e) { msg.textContent = e.message; } finally { btn.disabled = false; }
  };
  show("s-auth");
}

/* ---------------- pricing + checkout ---------------- */
async function pricing() {
  const { packages } = await api("/api/packages");
  const grid = el("div", { class: "packs" });
  for (const p of packages) {
    grid.append(el("div", { class: "card pack" + (p.code === "UNLIMITED" ? " unl" : "") },
      p.label ? el("div", { class: "pill" }, p.label) : null,
      el("h3", {}, p.name), el("div", { class: "pack-price mono" }, p.price),
      el("div", {}, p.credits ? `${p.credits} credits` : `${p.days} days unlimited scans`),
      p.credits ? el("div", { class: "dim" }, `${p.per_credit} per credit` + (p.saving ? ` · save ${p.saving} vs Starter` : "")) : el("div", { class: "dim" }, "Manually renewable. No automatic debit. Your credits are kept."),
      el("button", { class: "btn wide", onclick: () => buy(p.code) }, ME ? "Buy" : "Create account to buy")));
  }
  page("Pricing", el("p", { class: "hint" }, "Once-off packs, paid by bank transfer in South African rand. Credits never expire. One scan = 1 credit, charged only when a LONG or SHORT signal is delivered. NO TRADE, retakes and failures are free."), grid);
}
async function buy(code) {
  if (!ME) { location.hash = "#/register"; return; }
  try {
    const r = await post("/api/orders", { package: code });
    location.hash = `#/checkout/${r.order.id}`;
  } catch (e) { alert(e.message); }
}
async function checkout(id) {
  const { order: o, bank } = await api(`/api/orders/${id}`);
  const box = el("div");
  const statusCard = el("div", { class: "card" }, el("b", {}, `${o.package.name} · ${o.amount}`), " ", statusChip(o.status),
    el("div", { class: "dim" }, o.credits ? `${o.credits} credits` : `${o.days} days Unlimited`));
  box.append(statusCard);
  if (o.status === "AWAITING_PAYMENT") {
    box.append(el("div", { class: "card" + (bank.demo ? " warn" : "") },
      bank.demo ? el("p", {}, el("b", {}, "DEMO — fictional bank details. Do not send real money.")) : null,
      el("table", { class: "lv" }, ...[["Bank", bank.bank], ["Account name", bank.account_name], ["Account number", bank.account_number],
        ["Branch code", bank.branch_code], ["Amount", o.amount], ["Reference", o.reference]].map(([k, v]) => el("tr", {}, el("td", {}, k), el("td", {}, v)))),
      el("button", { class: "btn", onclick: () => navigator.clipboard && navigator.clipboard.writeText(o.reference) }, "Copy reference"),
      el("p", { class: "hint" }, "Use the reference exactly. Your order is approved after the owner matches the settled payment in the bank. A screenshot alone is not proof that funds arrived.")));
    const f = el("form", { class: "form card" },
      el("h3", {}, "I have paid"),
      field("Transfer reference you used", "reference", "text", { placeholder: o.reference, autocapitalize: "characters" }),
      el("label", { class: "field" }, el("span", {}, "Proof of payment (optional, image, max 3 MB)"), el("input", { type: "file", name: "proof", accept: "image/png,image/jpeg" })),
      el("button", { class: "big-btn", type: "submit" }, "I have paid"), el("p", { class: "hint", role: "status" }));
    f.onsubmit = async (ev) => {
      ev.preventDefault();
      const fd = new FormData(f);
      if (!fd.get("proof") || !fd.get("proof").size) fd.delete("proof");
      try {
        const r = await api(`/api/orders/${id}/submit`, { method: "POST", body: fd });
        alert(r.message);
        route();
      } catch (e) { f.lastChild.textContent = e.message; }
    };
    box.append(f);
  } else if (o.status === "PENDING") {
    box.append(el("p", {}, "Payment submitted. We aim to review it within 24 hours."));
  }
  page("Checkout", box, el("a", { class: "btn", href: "#/orders" }, "My orders"));
}
function statusChip(st) {
  const m = { AWAITING_PAYMENT: ["chip-wait", "Awaiting payment"], PENDING: ["chip-pend", "⏳ Pending review"], APPROVED: ["chip-ok", "✓ Approved"], REJECTED: ["chip-bad", "✕ Rejected"] };
  const [c, t] = m[st] || ["", st];
  return el("span", { class: `st ${c}` }, t);
}
async function orders() {
  const { orders } = await api("/api/orders");
  page("My orders", orders.length ? el("div", {}, ...orders.map((o) => el("a", { class: "card row-card", href: `#/checkout/${o.id}` },
    el("div", {}, el("b", {}, `${o.package.name} · ${o.amount}`), el("div", { class: "dim mono" }, o.reference), el("div", { class: "dim" }, fmtDate(o.created_at))),
    statusChip(o.status), o.review_note ? el("div", { class: "dim" }, o.review_note) : null))) : el("p", {}, "No orders yet."),
  el("a", { class: "btn", href: "#/pricing" }, "Buy credits"));
}
async function notifications() {
  const { notifications } = await api("/api/notifications");
  page("Notifications", ...notifications.map((n) => el("div", { class: "card small" + (n.read ? "" : " unread") }, n.text, el("div", { class: "dim" }, fmtDate(n.at)))),
    notifications.length ? null : el("p", {}, "Nothing yet."));
  await post("/api/notifications/read");
  renderTop();
}

/* ---------------- referrals + profile + history ---------------- */
async function referrals() {
  const r = await api("/api/referrals");
  const link = location.origin + r.path;
  page("Referrals",
    el("div", { class: "card" }, el("p", {}, "Share your link. When someone you referred makes their FIRST approved purchase, you get 5 credits. Signups alone, pending or rejected payments do not count."),
      el("div", { class: "mono linkbox" }, link),
      el("div", { class: "row" }, el("button", { class: "btn", onclick: () => navigator.clipboard.writeText(link).then(() => alert("Link copied")) }, "Copy Link"),
        navigator.share ? el("button", { class: "btn", onclick: () => navigator.share({ title: "Balding AI", text: "Chart screenshot scanner", url: link }).catch(() => {}) }, "Share") : null)),
    el("div", { class: "stats" }, stat("Signed up", r.signups), stat("Successful", r.successful), stat("Credits earned", r.credits_earned)),
    ...r.rewards.map((w) => el("div", { class: "card small" }, `${w.username} — +${w.credits} credits`, el("div", { class: "dim" }, fmtDate(w.at)))));
}
const stat = (k, v) => el("div", { class: "card stat" }, el("div", { class: "k" }, k), el("div", { class: "v mono" }, String(v)));

async function profile() {
  const w = await api("/api/wallet");
  const u = w.user;
  const pw = el("form", { class: "form card" }, el("h3", {}, "Change password"), field("Current password", "current", "password", { autocomplete: "current-password" }),
    field("New password (10+)", "new", "password", { autocomplete: "new-password", minlength: 10 }), el("button", { class: "btn", type: "submit" }, "Change password"), el("p", { class: "hint", role: "status" }));
  pw.onsubmit = async (ev) => {
    ev.preventDefault();
    try { await post("/api/auth/password", Object.fromEntries(new FormData(pw))); pw.lastChild.textContent = "Password changed. Other devices were logged out."; pw.reset(); }
    catch (e) { pw.lastChild.textContent = e.message; }
  };
  page("Profile",
    el("div", { class: "card" }, el("b", {}, u.username), el("div", { class: "dim" }, u.email), el("div", { class: "dim" }, "Joined " + fmtDate(u.joined)),
      el("div", { class: "stats" }, stat("Balance", u.is_owner ? "Owner — Unlimited" : `${u.credits}`), stat("Held by running scans", w.held))),
    el("div", { class: "card" }, el("h3", {}, "Unlimited"),
      u.unlimited_active ? el("p", {}, `Active until ${fmtDate(u.unlimited_until)}. Renewing early adds 30 days to this date.`) : el("p", {}, u.unlimited_until ? `Expired ${fmtDate(u.unlimited_until)}.` : "Not active."),
      el("button", { class: "btn", onclick: () => buy("UNLIMITED") }, u.unlimited_active ? "Renew (R800 / 30 days)" : "Get Unlimited (R800 / 30 days)")),
    el("div", { class: "row" }, el("a", { class: "btn", href: "#/orders" }, "My orders"), el("a", { class: "btn", href: "#/pricing" }, "Pricing"), el("a", { class: "btn", href: "#/history" }, "History"), el("a", { class: "btn", href: "#/backtest" }, "Backtest"),
      el("a", { class: "btn", href: "#/referrals" }, "Referrals"), el("a", { class: "btn", href: "#/notifications" }, "Notifications")),
    el("div", { class: "card" }, el("h3", {}, "Credit history"), w.ledger.length ? el("table", { class: "lv" },
      ...w.ledger.map((e) => el("tr", {}, el("td", {}, `${e.kind}${e.note ? " · " + e.note : ""}`, el("div", { class: "dim" }, fmtDate(e.at))),
        el("td", {}, (e.delta > 0 ? "+" : "") + e.delta + " → " + e.balance)))) : el("p", { class: "dim" }, "No credit changes yet.")),
    pw,
    el("button", { class: "btn wide ghost", onclick: async () => { await post("/api/auth/logout"); localStorage.removeItem("lastScan"); localStorage.removeItem("lastBatch"); sessionStorage.clear(); ME = null; renderTop(); location.hash = "#/"; } }, "Log out"));
}

async function historyPage() {
  const { history } = await api("/api/history");
  page("Last 20 signals",
    history.length ? el("div", {}, ...history.map((h) => el("a", { class: "card row-card", href: `#/scan/${h.id}` },
      el("div", {}, el("b", { class: h.direction === "LONG" ? "ok" : "bad" }, (h.direction === "LONG" ? "▲ " : "▼ ") + h.direction), ` ${h.market} · ${h.timeframe}`,
        el("div", { class: "mono dim" }, `E ≈${h.entry} · SL ≈${h.sl} · TP ≈${h.tp} · ${h.rr}R`),
        el("div", { class: "dim" }, `${h.score}/100 confluence · ${fmtDate(h.at)}`),
        el("div", {}, outcomeChip(h.outcome, h.realized_r), h.demo ? el("span", { class: "dim" }, " · demo chart") : null))))) : el("p", {}, "No signals yet. NO TRADE results are not saved here."),
    el("p", { class: "dim" }, "Outcome icons: ✓ win · ✗ loss · … waiting for entry · ◷ open · – expired · ? ambiguous · ⚠ incomplete data · ○ unverified."));
}
async function openScan(id) {
  const s = await api(`/api/scans/${id}`);
  S.scanId = id;
  renderResult(s);
}

/* ---------------- owner dashboard ---------------- */
async function admin() {
  if (!ME.is_owner) { page("Not allowed", el("p", {}, "This page is for the owner.")); return; }
  const [st, ord] = await Promise.all([api("/api/admin/stats"), api("/api/admin/orders")]);
  const usersBox = el("div"), scansBox = el("div"), adjBox = el("div"), refBox = el("div"), siteBox = el("div"), opsBox = el("div"), readyBox = el("div"), pricesBox = el("div");
  page("Owner dashboard",
    el("div", { class: "stats" }, stat("Users", st.users), stat("Valid scans", st.valid_scans), stat("Approved revenue", st.approved_revenue), stat("Pending payments", st.pending_payments)),
    el("h3", {}, "Pending payments"), ...(ord.pending.length ? ord.pending.map(orderCard) : [el("p", { class: "dim" }, "None pending.")]),
    el("details", {}, el("summary", { class: "btn" }, `Reviewed history (${ord.reviewed.length})`), ...ord.reviewed.map(orderCard)),
    el("h3", {}, "Users"), userSearch(usersBox), usersBox,
    el("details", { ontoggle: (e) => e.target.open && loadScans(scansBox) }, el("summary", { class: "btn" }, "Scans"), scansBox),
    el("details", { ontoggle: (e) => e.target.open && loadAdj(adjBox) }, el("summary", { class: "btn" }, "Adjustment history"), adjBox),
    el("details", { ontoggle: (e) => e.target.open && loadRefs(refBox) }, el("summary", { class: "btn" }, "Referrals"), refBox),
    el("details", { ontoggle: (e) => e.target.open && loadOps(opsBox) }, el("summary", { class: "btn" }, "Operations: pause, limits, costs, tracking"), opsBox),
    el("details", { ontoggle: (e) => e.target.open && loadPrices(pricesBox) }, el("summary", { class: "btn" }, "Price files for backtests"), pricesBox),
    el("details", { ontoggle: (e) => e.target.open && loadReadiness(readyBox) }, el("summary", { class: "btn" }, "Readiness checklist"), readyBox),
    el("details", { ontoggle: (e) => e.target.open && loadSite(siteBox) }, el("summary", { class: "btn" }, "Public site: tagline, counters, testimonials"), siteBox));
}
function orderCard(o) {
  const c = el("div", { class: "card" },
    el("div", { class: "row-card" }, el("div", {}, el("b", {}, `${o.payer.username}`), el("div", { class: "dim" }, o.payer.email)), statusChip(o.status)),
    el("div", { class: "mono" }, `${o.reference} · ${o.package.name} · ${o.amount}`),
    el("div", { class: "dim" }, `Submitted ${fmtDate(o.submitted_at)}` + (o.reviewer ? ` · reviewed by ${o.reviewer} ${fmtDate(o.reviewed_at)}` : "") + (o.bank_txn_ref ? ` · bank ref ${o.bank_txn_ref}` : "")),
    o.proof_id ? el("a", { href: `/api/proofs/${o.proof_id}`, target: "_blank", rel: "noopener" }, el("img", { class: "thumb", src: `/api/proofs/${o.proof_id}`, alt: "Payment proof (synthetic in demo)" })) : el("div", { class: "dim" }, "No proof attached"));
  if (o.status === "PENDING") {
    c.append(el("p", { class: "hint" }, "Approve only after the settled amount and reference appear in your bank."),
      el("div", { class: "row" },
        el("button", { class: "btn ok-btn", onclick: async () => {
          const ref = prompt(`Bank transaction reference for ${o.amount} with reference ${o.reference}:`);
          if (!ref) return;
          try { await post(`/api/admin/orders/${o.id}/approve`, { bank_txn_ref: ref }); admin(); } catch (e) { alert(e.message); }
        } }, "APPROVE"),
        el("button", { class: "btn bad-btn", onclick: async () => {
          const note = prompt("Reason shown to the customer (optional):", "Payment not found");
          if (note === null) return;
          try { await post(`/api/admin/orders/${o.id}/reject`, { note }); admin(); } catch (e) { alert(e.message); }
        } }, "REJECT")));
  }
  return c;
}
function userSearch(box) {
  const inp = el("input", { type: "search", placeholder: "Search username or email", "aria-label": "Search users" });
  const go = async () => {
    const { users } = await api(`/api/admin/users?q=${encodeURIComponent(inp.value)}`);
    box.replaceChildren(...users.map(userCard));
  };
  inp.addEventListener("change", go);
  go();
  return el("div", { class: "row" }, inp, el("button", { class: "btn", onclick: go }, "Search"));
}
function userCard(u) {
  const adjust = async (action) => {
    let amount = null;
    if (action !== "reset") {
      const a = prompt(action === "set" ? "Set balance to exactly:" : "Add how many credits?");
      if (a === null) return;
      if (!/^\d+$/.test(a.trim())) return alert("Enter a whole number of 0 or more.");
      amount = +a;
    }
    try {
      const pv = await post(`/api/admin/users/${u.id}/credits`, { action, amount, preview: true });
      const reason = prompt(`${u.username}: ${pv.old} → ${pv.new} credits. Reason (required):`);
      if (!reason) return;
      await post(`/api/admin/users/${u.id}/credits`, { action, amount, reason, op_id: opId() });
      admin();
    } catch (e) { alert(e.message); }
  };
  const unl = async (action) => {
    const reason = prompt(`${action === "extend" ? "Extend Unlimited by 30 days" : "Revoke Unlimited"} for ${u.username}. Reason (required):`);
    if (!reason) return;
    try { await post(`/api/admin/users/${u.id}/unlimited`, { action, reason }); admin(); } catch (e) { alert(e.message); }
  };
  return el("div", { class: "card" },
    el("b", {}, u.username), u.is_owner ? " (owner)" : "", el("div", { class: "dim" }, u.email),
    el("div", { class: "mono" }, `${u.credits} credits · ${u.valid_scans} valid scans`),
    el("div", { class: "dim" }, `Joined ${fmtDate(u.joined)} · Unlimited: ${u.unlimited_active ? "until " + fmtDate(u.unlimited_until) : "no"}`),
    el("div", { class: "row" }, el("button", { class: "btn", onclick: () => adjust("set") }, "Set"), el("button", { class: "btn", onclick: () => adjust("add") }, "Add"),
      el("button", { class: "btn", onclick: () => adjust("reset") }, "Reset to 0"), el("button", { class: "btn", onclick: () => unl("extend") }, "+30 days Unlimited"),
      u.unlimited_active ? el("button", { class: "btn", onclick: () => unl("revoke") }, "Revoke Unlimited") : null,
      el("button", { class: "btn ghost", onclick: async () => {
        try { const r = await post(`/api/admin/users/${u.id}/reset-link`, { reason: "account recovery" }); prompt("Send this link to the verified customer (valid 30 min):", location.origin + r.path); } catch (e) { alert(e.message); }
      } }, "Recovery link")));
}
async function loadScans(box) {
  const { scans } = await api("/api/admin/scans");
  box.replaceChildren(...scans.map((s) => el("div", { class: "card small" },
    el("b", {}, `${s.decision} ${s.market} ${s.timeframe}`), ` · ${s.user} · ${fmtDate(s.at)}` + (s.archived ? " · archived" : ""),
    s.entry ? el("div", { class: "mono" }, `E ≈${s.entry} SL ≈${s.sl} TP ≈${s.tp} · ${s.rr}R · ${s.score}/100 · outcome ${s.outcome}`) : null,
    ...s.notes.map((n) => el("div", { class: "dim" }, "Note: " + n.text)),
    el("div", { class: "row" }, el("a", { class: "btn", href: `#/scan/${s.id}` }, "Open"),
      el("button", { class: "btn", onclick: async () => { const t = prompt("Correction note (original levels stay unchanged):"); if (t) { await post(`/api/admin/scans/${s.id}/note`, { text: t }); loadScans(box); } } }, "Add note"),
      s.archived ? null : el("button", { class: "btn ghost", onclick: async () => { const r = prompt("Archive from the customer's history. Reason:"); if (r) { await post(`/api/admin/scans/${s.id}/archive`, { reason: r }); loadScans(box); } } }, "Archive")))));
}
async function loadAdj(box) {
  const { adjustments } = await api("/api/admin/adjustments");
  box.replaceChildren(adjustments.length ? el("table", { class: "lv" }, ...adjustments.map((a) => el("tr", {},
    el("td", {}, `${a.actor} → ${a.user}: ${a.field} ${a.action}`, el("div", { class: "dim" }, `${a.reason} · ${fmtDate(a.at)}`)), el("td", {}, `${a.old ?? "—"} → ${a.new ?? "—"}`)))) : el("p", { class: "dim" }, "No adjustments."));
}
async function loadRefs(box) {
  const r = await api("/api/admin/referrals");
  box.replaceChildren(el("div", { class: "stats" }, stat("Link clicks", r.clicks), stat("Referred signups", r.signups), stat("Rewards", r.rewards), stat("Credits awarded", r.credits_awarded)),
    ...r.top.map((t) => el("div", { class: "card small" }, `${t.username}: ${t.rewards} rewards, ${t.credits} credits`)));
}

/* ---------------- start ---------------- */
(async () => {
  const ref = new URLSearchParams(location.search).get("ref");
  await refreshMe().catch(() => {});
  if (ref && /^[A-Za-z0-9]{4,16}$/.test(ref)) {
    if (!localStorage.getItem("ref")) post(`/api/ref/${ref}/click`).catch(() => {});
    localStorage.setItem("ref", ref);
  }
  route();
})();
