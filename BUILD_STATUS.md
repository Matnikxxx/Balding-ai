# BUILD STATUS — updated 2026-12-19 (price-file import)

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
| Log This Trade | WORKING+TESTED (milestone C) | `c_flow.js` |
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
| Last 20 valid signals history with tracked outcome + labelled icons | WORKING+TESTED | `test_forward_tracking_checkpoint_and_restart` |
| Admin landing tagline / live counters toggle / testimonials (hidden until published) | WORKING+TESTED (C) | `test_site_settings_and_testimonials` |
| Admin market/timeframe performance, cost monitor, pause switch | WORKING+TESTED (D) | `test_pause_and_daily_limit`, d05 |

## Milestone C — MTF, Scan All, journal, calculator, PWA, public pages
| Feature | Status | Evidence |
|---|---|---|
| MTF toggle (per account, dashboard) + second screenshot through the same preview/crop | WORKING+TESTED | `c_flow.js` (c03, c04) |
| MTF rule: HTF map 5M→15M, 15M/30M→1H, 1H→4H, 4H→1D; 1D = Not applicable; bias = last BOS/CHoCH on completed HTF candles; +10 CONFIRMED / −10 CONFLICT / 0 NEUTRAL / 0 NOT VERIFIED; applied once, clamped 0–100 | WORKING+TESTED | `test_mtf_confirm_and_conflict`, `test_mtf_neutral` |
| NOT VERIFIED: missing, other market, wrong timeframe, last prices disagree, uploads >15 min apart, unreadable | WORKING+TESTED | `test_mtf_not_verified_cases` |
| MTF result section: both timeframes, status, reason, HTF screenshot with the break marked | WORKING+TESTED | c05 screenshot |
| Scan All 18 Markets: multi-upload, auto-match by chart title, manual Add/Replace, readability + market/timeframe/duplicate check BEFORE paying | WORKING+TESTED | `test_batch_precheck_before_payment`, c08 |
| Confirm screen with price and balance; 5 credits once (even if all NO TRADE); blocked below 5; owner/Unlimited 0; double tap = one charge | WORKING+TESTED | `test_batch_charges_5_once_even_if_no_trade`, `test_batch_blocked_below_5_and_owner_free`, c09 (double-click) |
| Progress "N of 18 checked", resume after reload/restart, refund once on crash | WORKING+TESTED | restart part of `test_batch_charges_5_once…`, `test_batch_crash_refunds_once` |
| Results: signals by confluence, NO TRADE with reason, failures; items say "Included in batch" | WORKING+TESTED | c10 |
| Journal: one entry per signal, read-only scanner levels, fills/fees/broker P&L/exit/emotion/notes(500), filters, summary, CSV (formula-safe, no-store), private | WORKING+TESTED | `test_journal_*`, c07 |
| Summary maths: skipped ≠ loss, unknown P&L not counted as zero, win rate shows its denominator | WORKING+TESTED | `test_journal_summary_unknown_and_skipped` |
| Position-size calculator: spot FX only (100,000/lot, 0.01 step, rounded down), user-entered quote→ZAR rate, estimates labelled; other instruments "Position size unavailable" | WORKING+TESTED | `test_position_size_maths`, c06 |
| Bottom nav Home / Accuracy / Journal / Profile (+Admin); Accuracy is an honest "no figures yet" page | WORKING+TESTED | screenshots |
| Landing (how it works, labelled illustrative fictional example, ICT explanations, 18 markets, 6 price cards, FAQ, footer), /about, /faq | WORKING+TESTED | c01, c02 |
| PWA: manifest, icons 192/512/maskable/apple 180/favicon, service worker caching only the public shell, never /api; offline paid action refused at once, nothing queued | WORKING+TESTED | `test_pwa_files_and_cache_policy`, offline + post-logout cache check in `c_flow.js` |
| "Add to Home Screen" on a real iPhone/Android | NOT TESTED | emulated Chromium only |
| MTF inside Scan All | NOT OFFERED | would need 36 uploads; the page says so |

## Milestone D — outcome tracking, accuracy, backtests, operations, recovery, handoff
| Feature | Status | Evidence |
|---|---|---|
| Canonical signals (immutable levels, strategy version, publication time, evidence); customer history links to them; same setup from many customers = one signal | WORKING+TESTED | `test_same_setup_from_many_customers_is_one_signal` |
| Fill policy: limit entry, target-before-entry not a win, same-candle order → finer data or AMBIGUOUS, gap losses, 7-day horizon, INCOMPLETE DATA | WORKING+TESTED | `test_fill_*`, `test_target_before_entry_*`, `test_unknown_order_*`, `test_gap_*`, `test_missing_data_*` |
| Screenshot not current (price at upload ≠ chart) → UNVERIFIED, never a forward prediction | WORKING+TESTED | `test_screenshot_not_current_is_not_a_prediction` |
| Catch-up processes every unchecked candle in order from a saved checkpoint; survives restart; owner "Catch up now"; last successful check shown; optional hourly thread | WORKING+TESTED | `test_forward_tracking_checkpoint_and_restart` (fixture data) |
| Public /accuracy (all states, wins, losses, rate with denominator, planned vs realized R, market/timeframe breakdown, ≥10 resolved before %) + personal (≥5, best group) ; demo/backtest/journal excluded | WORKING+TESTED | `test_accuracy_threshold_and_exclusions`, d04 |
| **Real forward tracking** | BLOCKED | needs a licensed market-data source; every real signal stays UNVERIFIED (shown honestly) |
| Backtest page: market, timeframe, MTF, 30/60/90/180/365 days; real coverage + candle count + truncation shown before paying | WORKING+TESTED | `test_backtest_billing_coverage_and_privacy`, d02 |
| Backtest engine: past-only charts through the same reader + strategy; MTF forming candle from closed data only; one trade per market, 10-candle cooldown; same fill policy | WORKING+TESTED | `test_backtest_uses_no_future_data` |
| Backtest billing: 2 credits (also with 0 signals), owner/Unlimited 0, failed run refunded once, double tap = one run, saved report free, resume from checkpoint after restart | WORKING+TESTED | `test_backtest_*`, `test_7_full_money_walk` |
| Backtest report: totals, rate + denominator, pending/unfilled/ambiguous, planned vs realized R, cumulative R, drawdown, confidence bands, dated trades, equity curve from 0, last five reports; labelled gross | WORKING+TESTED | d03/d07 |
| **Real backtests** | BLOCKED | needs licensed historical data. Demo mode uses FICTIONAL generated prices, clearly labelled |
| Owner operations: pause switch, daily analysis limit, usage + CPU time + cost estimate, jobs, failures, backtest usage | WORKING+TESTED | `test_pause_and_daily_limit`, d05 |
| Readiness screen naming every missing dependency | WORKING+TESTED | `test_readiness_names_missing_dependencies`, d06 |
| Backup / restore CLI (consistent while running; restore keeps old data aside) | WORKING+TESTED | `test_backup_and_restore_round_trip` |
| Restart keeps balances, approvals, signals, access rules, job checkpoints (test 13) | WORKING+TESTED | `test_13_restart_keeps_records_and_access`, restart parts of tracking/backtest/batch tests |
| Screens at 320/390/430 px without sideways scroll (accuracy, backtest, history, admin) | WORKING+TESTED (**emulated**) | `d_flow.js` |
| Handoff: HANDOFF.md (dependencies, test/production checklist, restore), README backups | DONE | |
| Real phones, real broker screenshots | NOT TESTED | |
| Password-reset email | BLOCKED | no email provider |

## After D — real prices for backtests
| Item | Status | Evidence |
|---|---|---|
| Import owner-exported OHLC (MT5 tab file, generic CSV, ISO or unix times, tz offset) with validation | WORKING+TESTED | `test_parse_price_formats_and_rejects_bad_files` |
| Admin upload/list/remove (fresh password) + CLI `import-prices`; backtests use imported prices, labelled real, not demo | WORKING+TESTED | `test_imported_prices_drive_backtests_not_live_tracking` |
| Timeframe finer than the file refused before charging; static files never used for live tracking | WORKING+TESTED | same |
| HistData.com zips (ASCII, MetaTrader, Excel formats), automatic EST→UTC, month-by-month merge | WORKING+TESTED | `test_histdata_zips_merge_month_by_month`; 3 months of M1 (130k candles) imports in 0.6 s |
| Backtest on a real exported file | NOT RUN | waiting for the owner's file |

## Next exact task
Owner: export one market's candles (MT5 → Symbols → Bars → Export, 1H or 15M, as many months as allowed) and send the
file; I import it and run the backtest. Then owner decisions, not code: (1) choose and license a market-data provider (may cost money; needs your approval) so
outcome tracking and backtests can run on real prices; (2) choose a host with persistent disk + HTTPS; (3) choose an
email provider. Then: implement that provider's `Source` adapter and test it against a week of real data.
