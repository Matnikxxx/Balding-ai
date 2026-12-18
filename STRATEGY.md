# Balding AI strategy — version smc-1.0.0 (reader-1.0.1)

The **reader** (`balding/reader.py`) turns pixels into candles. The **strategy engine**
(`balding/strategy.py`) decides. The engine never sees the image, filename or symbol.
No EMA/SMA/RSI/MACD/Bollinger/Stochastic/ATR/volume/news/momentum fallback.

## Reader
- Price axis: glyph-sized ink blobs grouped into text lines; the largest aligned column at the right is the axis. Each line is OCR'd (Tesseract, digits only).
- Ignored for calibration: coloured boxes (floating bid/ask badges, order tags), text with `:` (countdown timers), lines that do not fit the scale.
- Calibration: RANSAC over label pairs (≤2.5 px), then least-squares on inliers. Needs ≥3 distinct labels spanning ≥25% of the image height. Inverted (price rises downward), logarithmic and percentage scales are refused with the fix to apply.
- Pane: full-width separator lines that are not price-step gridlines split panes; the pane containing the calibrated labels is used (indicator panes ignored).
- Candles: the two dominant non-gridline colours; connected components; wick = full extent, body = median of edge columns. Wide blobs (stickers, drawings) are ignored; blobs inside them too. Missing candles under an object ⇒ RETAKE.
- Colour meaning: only clear green/teal = bullish and clear red = bearish. Other colours: meaning inferred from open ≈ previous close continuity; if not clearly better ⇒ RETAKE.
- Rightmost candle is always unconfirmed (still forming).
- Reading uncertainty per price = (1 px + fit RMS px) × price-per-pixel. Shown prices use at most the precision one pixel supports and carry `≈`. Printed labels are shown exactly as read.

## Engine
| Rule | Value |
|---|---|
| Pivot strength (left/right) | 5M 3 · 15M 3 · 30M 4 · 1H 5 · 4H 5 · 1D 6 |
| Pivot usable | only after its k right-side candles have closed |
| Plateau | adjacent equal highs/lows (≤½ uncertainty) collapse into one pivot |
| BOS | completed candle **closes** beyond the latest confirmed swing; each swing breaks once; wick only = no BOS |
| CHoCH | first break opposite the current trend |
| Displacement | body ≥60% of non-zero range and close in the outer 25%, within the last 3 candles up to the break, inside the leg |
| Bullish OB | last bearish candle before the first displacement candle; zone low→open (bearish: open→high). Flat blocks ignored |
| FVG | bullish: candle-3 low > candle-1 high with displacement middle candle; gap > 2× uncertainty |
| Zone invalidated | completed close beyond the far edge before the retest |
| Equilibrium | midpoint of the last 50 completed candles' high–low; below = discount, above = premium; equal = neither. <50 completed ⇒ RETAKE |
| Sweep | candle wicks beyond a pre-existing confirmed swing and closes back, before the break |
| Sessions (UTC) | Asia 00–02, London 07–10, New York 12–15 (start incl., end excl.). Only with verified chart time + timezone; none on 1D. Milestone A never verifies chart time ⇒ no session points |

### Signal
LONG: bullish BOS/CHoCH with displacement → later completed candle retests a still-valid bullish OB/FVG → entry (zone top) in discount.
SHORT mirrored. Only breaks after the latest opposing break are considered; newest first; OB preferred over FVG.
- Entry = proximal zone edge. SL = OB far edge; for FVG entries the leg's protecting swing.
- TP = **nearest** confirmed, unswept opposing swing beyond entry (equal levels within 2× uncertainty merge to the outermost).
- Rejected if SL or TP was already touched from the retest to the right edge (forming candle included).
- RR = |TP−entry| / |entry−SL|, checked with ±2× uncertainty. All of range ≥1.5 ⇒ OK; all <1.5 ⇒ NO TRADE (actual RR shown); straddles 1.5 ⇒ RETAKE.
- Close margin at the break ≤ uncertainty, entry within uncertainty of equilibrium, or entry–SL ≤ 2× uncertainty ⇒ RETAKE.

### Confluence (shown as "N/100 confluence", never a win probability)
BOS +25 · CHoCH in sequence +10 · OB +20 · FVG +15 · sweep +15 · premium/discount +10 · displacement +10 · London/NY +15 or Asia +8 (verified time only) · RR>3 +5. Each once, capped at 100. MTF ±10 arrives in milestone C.

## Multi-Timeframe Confirmation (optional, per account)
- Higher timeframe: 5M→15M, 15M→1H, 30M→1H, 1H→4H, 4H→1D. 1D: not applicable.
- The second screenshot must show the same market and the required timeframe, be uploaded within 15 minutes of the first, and its last price must match the primary last price within (primary last candle range + 3 × primary reading error + 2 × HTF reading error). Otherwise: NOT VERIFIED, no score change.
- HTF bias = direction of the last BOS/CHoCH that closed on a completed HTF candle (the forming candle is never used). No break: NEUTRAL.
- Same direction as the LONG/SHORT: CONFIRMED +10. Opposite: CONFLICT −10. NO TRADE: shown for information, no change. Applied once after the base score is capped; final score clamped to 0–100.

## Outcome tracking (fill policy) — used for /accuracy and backtests
- Each LONG/SHORT becomes one canonical signal (strategy version, publication time, levels, evidence). The same setup
  uploaded by several customers within 4 candles (minimum 1 hour), with levels within 2× reading error, is ONE signal.
- Forward tracking needs a licensed price source. First check: the source price at upload time must match the chart's
  last price within max(3 × reading error, 0.1 %). Otherwise UNVERIFIED (screenshot not current or a different feed).
- Only candles that START after publication count. Entry = limit order at the entry price.
- Target touched before the entry fills: EXPIRED, never a win. Entry and target, or stop and target, in one candle:
  finer candles decide if available; otherwise AMBIGUOUS. The favourable outcome is never assumed.
- WIN = +planned RR. LOSS = −1R, or worse if the candle opened beyond the stop.
- Horizon 7 days: unfilled → EXPIRED; still open → EXPIRED, marked at the last close. Missing data → INCOMPLETE DATA.
- Catch-up processes every unchecked completed candle in order from each signal's saved checkpoint.
- Public accuracy: non-demo canonical signals only. Win rate = wins ÷ (wins + losses), shown only after 10 resolved
  signals in that group (personal: 5). Backtests, journal entries and demo charts are never counted.

## Backtests
- Each decision: the chart is drawn from the last 120 candles that had CLOSED by that time (the decision candle is the
  rightmost, read as still forming), scaled only from those candles, then read by the same reader and strategy.
- MTF: the higher-timeframe chart's forming candle is rebuilt only from lower-timeframe candles already closed.
- Up to 500 evaluated candles after 120 warm-up candles; the real covered range is shown before paying.
- One open trade per market; 10-candle cooldown after a trade closes. Same fill policy as above.
- Gross results: spread, fees and slippage are not modelled. R is simulated, not rand.
