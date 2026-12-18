# Balding AI — chart screenshot scanner (milestone A)

## Run it (computer or server)
```
sudo apt-get install -y tesseract-ocr
pip install -r requirements.txt
python -m balding.app          # http://localhost:8000
```
Open it on your phone: same Wi-Fi, visit `http://<computer-ip>:8000`.
Data (SQLite + private uploads) lives in `./data` (change with `BALDING_DATA=/path`).

## Test it
```
python -m pytest -q            # browser test needs node + playwright: NODE_PATH=$(npm root -g)
```
Make demo charts: `python -c "from balding import synth; synth.render(synth.scenario_long()).save('long.png')"`

## Files
- `balding/reader.py` pixels → labels, calibration, candles · `balding/strategy.py` rules (see STRATEGY.md)
- `balding/pipeline.py` evidence → image coordinates · `balding/app.py` API + jobs · `static/` phone UI
- `balding/synth.py` fictional test charts (never used by the scanner)

## Not production-ready yet
No logins, credits, HTTPS, rate limits or backups yet (milestone B/D). Do not put it on the internet with real customers.
Backup now = copy the `data/` folder while the app is stopped.
