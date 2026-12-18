# BUILD STATUS — updated 2026-12-18 (milestone B)

Legend: **WORKING+TESTED** · WORKING (untested) · UNFINISHED · BLOCKED

## Milestone A — scanner
| Feature | Status | Evidence |
|---|---|---|
| Upload PNG/JPEG, preview, crop (local, full-res), replace, cancel | WORKING+TESTED | Playwright flow `tests/ui_check.js` |
| Validation: type, 10 MB, 300×200–8000×8000, EXIF orientation, metadata stripped, private storage, no-store | WORKING+TESTED | `test_upload_validation_and_metadata_stripped` |
| Market/timeframe detected from title, tap to confirm, mismatch must be resolved | WORKING+TESTED | `test_market_mismatch_must_be_resolved` |
| Right-axis reading (≥3 labels, check vs others), badges/timers ignored | WORKING+TESTED | `test_reader_matches_truth_within_tolerance` (≤1.5 px OHLC error, dark+light) |
| Show Prices Read (boxes on the printed labels, used/ignored/rejected) | WORKING+TESTED | screenshots |
| Indicator pane ignored; custom colours only when identifiable | WORKING+TESTED | `test_6_indicator_pane_and_custom_colours` |
| Unsupported: log, %, inverted, line chart named with fix | WORKING+TESTED | `test_unsupported_scales_named`, `test_line_chart_unsupported` |
| Heikin-Ashi / Renko | WORKING (title keyword only) | not tested; HA without a title label is NOT detectable yet |
| Strategy engine (BOS/CHoCH, displacement, OB, FVG, sweep, P/D, RR, nearest target) | WORKING+TESTED | tests 1–5 |
| LONG / SHORT / NO TRADE (+wait condition, key levels, actual RR) / RETAKE / UNAVAILABLE+Retry | WORKING+TESTED | tests 5 |
| Annotated/Original, evidence tap highlights, every BOS/CHoCH candle listed | WORKING+TESTED | `test_viewports_and_rotation_keep_highlight_on_candle` (320/390/430/landscape, **emulated**) |
| Full Screen with 2×/3× zoom | WORKING (untested) | |
| Jobs survive reconnect; restart marks unfinished jobs failed (honest) | WORKING+TESTED | `test_results_survive_restart_...` |
| Chart time from x-axis | UNFINISHED | shown as "not verified" ⇒ no session points |
| Log This Trade | UNFINISHED (milestone C) | button disabled |
| Real screenshots from TradingView/MT4/MT5 phones | NOT TESTED | only synthetic charts so far — see risks |

## Milestone B — accounts, owner, wallet, payments, referrals
| Feature | Status | Evidence |
|---|---|---|
| Register (unique email + username, scrypt hash), login, logout, profile, change password | WORKING+TESTED | `test_logout_and_password_reset`, browser `payment_flow.js` |
| New customers start at exactly 0 credits; 0 credits ⇒ "Buy credits to scan" (402) | WORKING+TESTED | `test_7_credit_walk` |
| Account recovery: reset token (30 min, one use, logs out other sessions) | WORKING+TESTED | email delivery BLOCKED (no email provider); owner sends a "Recovery link" by hand instead |
| Owner only via server CLI `python -m balding.manage create-owner` — never by email or first signup | WORKING+TESTED | `test_owner_is_not_made_by_email_or_first_signup` |
| Server-side owner checks on every admin route; fresh password (10 min) for money/access changes | WORKING+TESTED | `test_8_...`, `test_sensitive_owner_actions_need_fresh_password` |
| CSRF on every POST, secure session cookie (HttpOnly, SameSite=Lax, Secure via env), CSP, rate limits | WORKING+TESTED (CSRF) / WORKING (rate limits, in-memory) | `test_csrf_required` |
| Credit ledger with unique operation IDs; atomic conditional updates; no negative balance | WORKING+TESTED | `test_10_concurrent_charges_cannot_go_negative` (12 threads, 3 credits) |
| Charge 1 only when a LONG/SHORT is saved (same commit); NO TRADE/retake/failure/reopen/retry free; credit hold while running | WORKING+TESTED | `test_7_credit_walk`, `test_failed_scan_costs_nothing` |
| Owner + active Unlimited scan free; Unlimited never admin | WORKING+TESTED | `test_8_...` |
| One server-side catalogue (versioned), derived per-credit/savings, honest labels | WORKING+TESTED | `test_catalogue_matches_spec` |
| Orders: server price/credits only, unique reference, immutable snapshot, "I have paid" + synthetic proof → PENDING | WORKING+TESTED | `test_client_price_is_ignored` |
| Approve/Reject once (conditional status flip); one bank transaction ref ⇒ one order | WORKING+TESTED | `test_10_one_transfer_cannot_approve_two_orders`, `test_10_concurrent_approvals_grant_once` |
| Private proofs (payer + owner only, no-store, size-limited, metadata stripped) | WORKING+TESTED | `test_8_...`, `test_11_...` |
| Unlimited: early renewal keeps days; credits untouched and usable after expiry; Renew button | WORKING+TESTED | `test_10_unlimited_early_renewal_and_expiry` |
| Referrals: link, Copy, native Share, click count, 5 credits once on first approved purchase (incl. Unlimited) | WORKING+TESTED | `test_10_referral_awards_once_on_first_paid_purchase` |
| In-app notifications (bell), order history with status | WORKING+TESTED | browser flow |
| Low-credit notices (2–3 dismissible, 1 "Last credit", 0 "Buy credits to scan"), hidden for owner/Unlimited | WORKING (untested for 1–3) | |
| Admin: stats cards, pending first, reviewed history, user search, Set/Add/Reset with before/after + reason, Unlimited extend/revoke, adjustment history, scans with notes/archive, referral stats | WORKING+TESTED (API) | `test_9_set_add_reset_with_audit`; browser screens checked by eye |
| Customer A cannot open B's scan, screenshot, order, proof | WORKING+TESTED | `test_11_customer_a_cannot_open_customer_b_records` |
| Last 20 valid signals history | WORKING+TESTED | outcome always UNVERIFIED until milestone D |
| Admin market/timeframe performance, cost monitor, pause switch, landing/testimonial editing | UNFINISHED | milestones C/D |

## Milestones C–D
UNFINISHED: MTF, Scan All, journal, calculator, PWA, public pages (C); outcome tracking, /accuracy, backtests, cost monitor, backups, readiness screen (D).
BLOCKED: backtests + outcome tracking need a licensed historical data source (none approved); password-reset email needs an email provider.

## Next exact task
Milestone C step 1: Multi-Timeframe Confirmation toggle (saved per account) and second-screenshot flow, using only higher-timeframe candles closed by the primary decision time.
