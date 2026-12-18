# Balding AI — chart screenshot scanner (milestones A–C)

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
- `BALDING_DEMO=1` shows password-reset links on screen (demo only; never in production)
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
- `balding/synth.py` fictional test charts (never used by the scanner)

## Not production-ready yet
No HTTPS setup, backups, email delivery or cost monitoring yet (milestone D). Do not put it on the internet with real customers or real payments yet.
Backup now = copy the `data/` folder while the app is stopped.
