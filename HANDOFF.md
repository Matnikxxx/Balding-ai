# Owner handoff — Balding AI

## What it needs that this build does not include
| Dependency | Why | Status |
|---|---|---|
| A server with **persistent disk** | balances, orders, screenshots live in `data/` | You choose. Many free hosts wipe files on redeploy: do not use those. |
| **HTTPS** (domain + certificate, e.g. a reverse proxy) | passwords, screenshots, payment proofs | Not set up. Then set `BALDING_SECURE_COOKIES=1`. |
| **Tesseract OCR** on the server | reads the price axis | `apt-get install tesseract-ocr` (free, runs locally, not metered). |
| **Email provider** | password-reset emails | Not connected. Until then: Admin → user → Recovery link, sent by you. |
| **Your own price files** (MT5 export or HistData.com M1 zips) | backtests on real prices | Free. Admin → Price files for backtests (several files/zips at once; new months merge into existing), or `python -m balding.manage import-prices EURUSD a.csv b.zip --tz 2`. Time zone: your MT5 server is UTC+2 all year (`--tz 2`); HistData is detected automatically (EST without DST, −5). You are responsible for your broker's/platform's terms on reusing its data. Static files never drive live outcome tracking. |
| **Licensed market data** (live intraday OHLC, the 18 markets) | outcome tracking (/accuracy) | Not connected. Without it every signal stays UNVERIFIED. The code has one interface (`balding/marketdata.py: Source`) to plug a provider into. Choose a provider whose licence allows this use; it may cost money. I will not connect one without your approval. |
| Scheduler | hourly outcome check | Built in (`BALDING_TRACKER_HOURLY=1`) if the app runs continuously; otherwise press Catch up now. |
| Backups off the server | recovery | `python -m balding.manage backup` daily, then copy the archive somewhere private. |

## Test vs production — checklist
- [ ] Separate folders: production `BALDING_DATA=/srv/balding/data`; never point a test copy at it.
- [ ] `BALDING_DEMO` is **unset** in production (it shows recovery links on screen and enables fictional backtest data).
- [ ] `BALDING_SECRET_KEY` set (long random value), different from any test copy.
- [ ] Real bank details set ONLY on the server via `BALDING_BANK_*`. Never type them into a chat or commit them.
- [ ] HTTPS working, then `BALDING_SECURE_COOKIES=1`.
- [ ] Owner created on the server: `python -m balding.manage create-owner ...` (hidden password prompt).
- [ ] Test accounts and fictional orders are not copied into production (start production from an empty `data/`).
- [ ] Daily usage limit set (Admin → Operations) so a burst of uploads cannot overload the server.
- [ ] First backup made and a restore tried on a spare copy.
- [ ] Admin → Readiness checklist shows "Ready for real customers."

## Daily operation (from your phone)
- Admin → Pending payments: check your banking app, then Approve with the bank's transaction reference.
- Admin → Operations: pause switch, daily limit, today's usage and processing cost, jobs and failures, Catch up now.
- Admin → Readiness checklist: what is still missing.

## Restore after a problem
1. Stop the app.
2. `python -m balding.manage restore backups/balding-backup-<time>.tar.gz --yes`
3. Start the app. The previous `data/` was moved to `data-before-restore-<time>/`, not deleted.
