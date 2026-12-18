# BUILD STATUS — updated 2026-12-18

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

## Milestones B–D
All UNFINISHED: accounts/owner/credits/orders/referrals/admin (B); MTF, Scan All, journal, calculator, PWA, public pages (C); outcome tracking, /accuracy, backtests, handoff (D).
Backtests + outcome tracking are BLOCKED on a licensed historical data source (none approved).
Scan ownership: until B, results are protected only by unguessable 128-bit IDs (no login).

## Next exact task
Milestone B step 1: User model + hashed passwords + sessions + CSRF + credit ledger with unique operation IDs; charge 1 credit only after a LONG/SHORT is saved.
