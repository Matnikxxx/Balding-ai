# Balding AI — chart screenshot scanner (milestones A–D)

## Run it (computer or server)
```
sudo apt-get install -y tesseract-ocr
pip install -r requirements.txt
python -m balding.app          # http://localhost:8000
```
Create your owner account (on the server, never over the web):
```
python -m balding.manage create-owner --email you@example.com --username owner
```
You type the password at a hidden prompt. Then open it on your phone: same Wi-Fi, visit `http://<computer-ip>:8000` and log in.

Settings (environment variables, set on the server — never paste them into a chat):
- `BALDING_SECRET_KEY` session signing key (otherwise generated into `data/secret_key`)
- `BALDING_SECURE_COOKIES=1` when served over HTTPS
- `BALDING_BANK_NAME`, `BALDING_BANK_ACCOUNT_NAME`, `BALDING_BANK_ACCOUNT_NUMBER`, `BALDING_BANK_BRANCH` real transfer details; without them the app shows fictional DEMO details
- `BALDING_DEMO=1` demo only: shows password-reset links on screen and lets the backtest page use FICTIONAL prices; demo signals never enter public accuracy. Never in production.
- `BALDING_TRACKER_HOURLY=1` runs the outcome check every hour inside the app (otherwise use Admin → Operations → Catch up now)
- Real prices for backtests: `python -m balding.manage import-prices MARKET file.csv [--tz HOURS]` or Admin → Price files (MT5 "Export bars", HistData.com zips, or any time,open,high,low,close CSV; months merge; stored in `data/prices/`)
- `BALDING_BACKTEST_MAX_BARS` evaluated candles per backtest (default 500)
- `BALDING_BACKUP_DIR` where `manage backup` writes archives (default `./backups`)
Data (SQLite + private uploads) lives in `./data` (change with `BALDING_DATA=/path`).

## Test it
```
python -m pytest -q            # browser test needs node + playwright: NODE_PATH=$(npm root -g)
```
Make demo charts: `python -c "from balding import synth; synth.render(synth.scenario_long()).save('long.png')"`

## Files
- `balding/reader.py` pixels → labels, calibration, candles · `balding/strategy.py` rules (see STRATEGY.md)
- `balding/pipeline.py` evidence → image coordinates · `balding/app.py` API + jobs · `static/` phone UI
- `balding/models.py` database records · `balding/money.py` catalogue, ledger, orders, Unlimited, referrals
- `balding/auth.py` accounts, sessions, CSRF · `balding/admin.py` owner API · `balding/manage.py` owner setup
- `balding/jobs.py` background scans + Scan All batches (resume, refund) · `balding/batch.py` Scan All API
- `balding/journal.py` private trade journal + CSV · `balding/site.py` calculator, public site settings
- `static/pages.js` dashboard, Scan All, journal, accuracy, landing/about/FAQ · `static/sw.js` service worker (public shell only)
- `tools/make_icons.py` regenerates the app icons
- `balding/tracking.py` outcome tracking + accuracy · `balding/marketdata.py` data-source interface (no licensed source yet)
- `balding/backtest.py` backtests · `balding/ops.py` pause, limits, costs, readiness · `balding/backup.py` backup/restore
- `balding/synth.py` fictional test charts (never used by the scanner)

## Backups (do this daily)
```
python -m balding.manage backup                 # writes backups/balding-backup-<time>.tar.gz (safe while running)
python -m balding.manage restore backups/balding-backup-<time>.tar.gz --yes   # STOP the app first
```
The archive holds the database, private screenshots, payment proofs and the session key. Keep it private and off the
server (download it, or copy it to private storage). Restore moves the current `data/` aside to
`data-before-restore-<time>/`; nothing is deleted. Before going live, see HANDOFF.md.

## Not production-ready yet
Admin → Readiness checklist shows what is still missing (HTTPS, real bank details on the server, email provider,
licensed market data, backups). Do not take real customers or payments until it says "Ready". See HANDOFF.md.
