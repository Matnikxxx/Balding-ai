"""Synthetic chart generator for tests and demos. Fictional data only.

The reader under test receives ONLY the rendered PNG. The OHLC truth returned here
is used by tests to measure reading error, never passed to the scanner.
"""
from __future__ import annotations

import math
import random

from PIL import Image, ImageDraw, ImageFont

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
FONT_B = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

THEMES = {
    "dark": dict(bg=(19, 23, 34), grid=(42, 46, 57), text=(178, 181, 190), up=(38, 166, 154), down=(239, 83, 80)),
    "light": dict(bg=(255, 255, 255), grid=(224, 227, 235), text=(19, 23, 34), up=(8, 153, 129), down=(242, 54, 69)),
}


def legs(start: float, spec: list, seed: int = 1) -> list[dict]:
    """spec: list of (n, delta, style) legs or ("candle", o, h, l, c) inserts. style: 'norm' | 'disp'."""
    rnd = random.Random(seed)
    out, price = [], start
    for item in spec:
        if item[0] == "candle":
            _, o, h, l, c = item
            out.append(dict(o=o, h=h, l=l, c=c))
            price = c
            continue
        n, delta, style = item
        steps = [delta / n * (0.8 + 0.4 * rnd.random()) for _ in range(n)]
        k = delta / sum(steps)
        for s in steps:
            s *= k
            o, c = price, price + s
            w = abs(s) * (0.08 if style == "disp" else 0.6)
            out.append(dict(o=o, h=max(o, c) + w, l=min(o, c) - w, c=c))
            price = c
    return out


def mirror(ohlc: list[dict], center: float) -> list[dict]:
    return [dict(o=2 * center - b["o"], c=2 * center - b["c"], h=2 * center - b["l"], l=2 * center - b["h"]) for b in ohlc]


def _nice_step(span: float, target: int = 9) -> float:
    raw = span / target
    e = 10 ** math.floor(math.log10(raw))
    for m in (1, 2, 2.5, 5, 10):
        if raw <= m * e:
            return m * e
    return 10 * e


def render(ohlc, *, theme="dark", title="EURUSD · 15 · FX", W=1080, H=720, decimals=4, label_offset=0.0,
           badge=True, countdown=True, sticker=None, rsi_pane=False, axis=True, colors=None, line_chart=False,
           axis_mode="linear"):
    t = dict(THEMES[theme])
    if colors:
        t["up"], t["down"] = colors
    img = Image.new("RGB", (W, H), t["bg"])
    d = ImageDraw.Draw(img)
    font = ImageFont.truetype(FONT, 15)
    tfont = ImageFont.truetype(FONT_B, 18)
    axis_w = 96
    pw = W - axis_w
    top, bottom = 50, H - 40
    rsi_top = None
    if rsi_pane:
        rsi_top = int(H * 0.72)
        bottom = rsi_top - 6
    hi = max(b["h"] for b in ohlc)
    lo = min(b["l"] for b in ohlc)
    pad = (hi - lo) * 0.08
    pmax, pmin = hi + pad, lo - pad

    def y(p):
        return top + (pmax - p) / (pmax - pmin) * (bottom - top)

    step = _nice_step(pmax - pmin)
    if axis_mode == "log":  # labels placed on a logarithmic scale spanning 20k-60k
        for val in range(20000, 60001, 5000):
            yy = round(bottom - (math.log(val) - math.log(19000)) / (math.log(62000) - math.log(19000)) * (bottom - top))
            d.line([(0, yy), (pw - 1, yy)], fill=t["grid"])
            d.text((pw + 10, yy), f"{val:,}", font=font, fill=t["text"], anchor="lm")
    v = math.ceil(pmin / step) * step
    while v <= pmax and axis_mode != "log":
        yy = round(y(v))
        d.line([(0, yy), (pw - 1, yy)], fill=t["grid"])
        if axis:
            shown = (pmax + pmin - v) if axis_mode == "inverted" else v
            txt = f"{shown + label_offset:.{decimals}f}"
            if axis_mode == "percent":
                txt = f"{(v - pmin) / (pmax - pmin) * 10 - 5:.2f}%"
            d.text((pw + 10, yy), txt, font=font, fill=t["text"], anchor="lm")
        v += step
    n = len(ohlc)
    sp = (pw - 40) / n
    cw = max(3, int(sp * 0.64) | 1)
    for i in range(0, n, 12):
        x = round(20 + i * sp + sp / 2)
        d.line([(x, top - 10), (x, bottom)], fill=t["grid"])
    if line_chart:
        pts = [(20 + i * sp + sp / 2, y(b["c"])) for i, b in enumerate(ohlc)]
        d.line(pts, fill=(41, 98, 255), width=2)
    else:
        for i, b in enumerate(ohlc):
            xc = round(20 + i * sp + sp / 2)
            col = t["up"] if b["c"] >= b["o"] else t["down"]
            d.line([(xc, round(y(b["h"]))), (xc, round(y(b["l"])))], fill=col)
            y0, y1 = round(y(max(b["o"], b["c"]))), round(y(min(b["o"], b["c"])))
            d.rectangle([xc - cw // 2, y0, xc + cw // 2, max(y1, y0 + 1)], fill=col)
    d.text((14, 14), title, font=tfont, fill=t["text"])
    if axis:
        d.line([(pw, 0), (pw, H)], fill=t["grid"])
    last = ohlc[-1]
    if badge and axis:
        yy = round(y(last["c"]))
        col = t["up"] if last["c"] >= last["o"] else t["down"]
        bh = 40 if countdown else 22
        d.rectangle([pw + 2, yy - 11, W - 2, yy - 11 + bh], fill=col)
        d.text((pw + 8, yy), f"{last['c'] + label_offset:.{decimals + 1}f}", font=font, fill=(255, 255, 255), anchor="lm")
        if countdown:
            d.text((pw + 8, yy + 18), "04:12", font=font, fill=(255, 255, 255), anchor="lm")
    if sticker:
        sx, sy = int(pw * 0.38), top + 6
        d.rounded_rectangle([sx, sy, sx + 150, sy + 46], 8, fill=t["up"])
        d.text((sx + 75, sy + 23), sticker, font=tfont, fill=(255, 255, 255), anchor="mm")
    if rsi_pane:
        d.line([(0, rsi_top), (W, rsi_top)], fill=t["text"])
        r_top, r_bot = rsi_top + 8, H - 40
        pts = [(20 + i * sp + sp / 2, r_top + (r_bot - r_top) * (0.5 + 0.35 * math.sin(i / 5))) for i in range(n)]
        d.line(pts, fill=(126, 87, 194), width=2)
        for val, frac in (("70", 0.2), ("30", 0.8)):
            yy = r_top + (r_bot - r_top) * frac
            d.line([(0, yy), (pw, yy)], fill=t["grid"])
            d.text((pw + 10, yy), val, font=font, fill=t["text"], anchor="lm")
    return img


# ---------------------------------------------------------------- scenarios (EURUSD-like prices)

def scenario_long(seed=3, ob_low=1.0826):
    """Downtrend, sell-side sweep, bullish CHoCH with displacement, OB retest in discount, unswept high above.
    ob_low=1.0786 widens the stop so the nearest target only gives ~1.2R (NO TRADE)."""
    return legs(1.0900, [
        (6, +0.0030, "norm"),   # rise to swing high ~1.0930
        (10, -0.0060, "norm"),  # fall to 1.0870
        (5, +0.0025, "norm"),   # lower high 1.0895
        (9, -0.0060, "norm"),   # 1.0835 swing low
        (5, +0.0030, "norm"),   # 1.0865 lower high (the swing that gets broken)
        (6, -0.0033, "norm"),   # 1.0832
        ("candle", 1.0832, 1.0836, 1.0818, 1.0834),  # wicks under the 1.0830 low, closes back above: sweep
        (3, +0.0004, "norm"),
        ("candle", 1.0838, 1.0840, ob_low, 1.0828),  # last bearish candle before displacement = bullish OB
        (3, +0.0056, "disp"),   # displacement closes above ~1.0870 -> CHoCH
        (4, +0.0012, "norm"),   # ~1.0896 high
        (7, -0.0057, "norm"),   # retrace into the OB
        (3, +0.0006, "norm"),
    ], seed)


def scenario_wick_only(seed=5):
    """Range with highs near 1.0860; the last completed candle wicks above but closes back below."""
    spec = [(6, -0.0030, "norm")]
    for k in range(4):
        spec += [(6, +0.0040 - 0.0002 * k, "norm"), (6, -0.0040 + 0.0002 * k, "norm")]
    spec += [(5, +0.0030, "norm"), ("candle", 1.0858, 1.0874, 1.0852, 1.0856), ("candle", 1.0856, 1.0858, 1.0850, 1.0852)]
    return legs(1.0850, spec, seed)


def aggregate(ohlc: list[dict], k: int) -> list[dict]:
    """Group k candles into one, aligned to the END so the last group holds the forming candle."""
    out, start = [], len(ohlc) % k
    groups = ([ohlc[:start]] if start else []) + [ohlc[i:i + k] for i in range(start, len(ohlc), k)]
    for g in groups:
        out.append(dict(o=g[0]["o"], c=g[-1]["c"], h=max(b["h"] for b in g), l=min(b["l"] for b in g)))
    return out


def htf_of(primary: list[dict], trend="up", k=4, seed=7) -> list[dict]:
    """Higher-timeframe view of the SAME fictional price path: long history (trend) + primary, aggregated by k."""
    hist = legs(0.0, [(40, +0.0200, "norm"), (40, -0.0100, "norm"), (40, +0.0100, "norm"), (40, -0.0006, "norm")], seed)
    if trend == "down":
        hist = mirror(hist, 0.0)
    elif trend == "flat":
        hist = legs(0.0, [(20, +0.0015, "norm"), (20, -0.0015, "norm")] * 4, seed)
    shift = primary[0]["o"] - hist[-1]["c"]
    hist = [{key: v + shift for key, v in b.items()} for b in hist]
    return aggregate(hist + primary, k)
