"""Screenshot reader: image pixels -> candles, price-axis labels, calibration, uncertainty.

The reader never sees generator data, symbols from filenames, or any expected answer.
It only extracts what is visible. Trade decisions live in strategy.py.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

import numpy as np
import pytesseract
from PIL import Image, ImageOps
from scipy import ndimage

READER_VERSION = "reader-1.0.1"  # 1.0.1: shapes cut by the axis edge (price badges) ignored
NUM_WHITELIST = "-c tessedit_char_whitelist=0123456789.,:%-"


class ReadIssue(Exception):
    """The image cannot support analysis. kind: 'retake' or 'unsupported'."""

    def __init__(self, kind: str, fix: str, detail: str = ""):
        super().__init__(fix)
        self.kind, self.fix, self.detail = kind, fix, detail


@dataclass
class Calibration:
    a: float  # price per pixel row (negative: price falls as y grows)
    b: float
    rms_px: float
    decimals: int
    tick_step: float

    def price(self, y: float) -> float:
        return self.a * y + self.b

    def y(self, price: float) -> float:
        return (price - self.b) / self.a

    @property
    def px_price(self) -> float:
        return abs(self.a)


@dataclass
class Reading:
    width: int
    height: int
    theme: str
    labels: list = field(default_factory=list)
    calibration: Calibration | None = None
    pane: dict = field(default_factory=dict)
    candles: list = field(default_factory=list)
    candle_colors: dict = field(default_factory=dict)
    direction_method: str = ""
    detected_market: str | None = None
    detected_timeframe: str | None = None
    title_text: str = ""
    warnings: list = field(default_factory=list)
    price_err: float = 0.0
    display_decimals: int = 4


# ---------------------------------------------------------------- helpers

def load_rgb(path_or_img) -> np.ndarray:
    img = path_or_img if isinstance(path_or_img, Image.Image) else Image.open(path_or_img)
    img = ImageOps.exif_transpose(img)
    return np.asarray(img.convert("RGB"))


def background(arr: np.ndarray) -> np.ndarray:
    q = (arr // 16).reshape(-1, 3).astype(np.int32)
    keys = q[:, 0] * 256 + q[:, 1] * 16 + q[:, 2]
    mode = np.bincount(keys).argmax()
    sel = keys == mode
    return arr.reshape(-1, 3)[sel].mean(0)


def dist(arr: np.ndarray, color) -> np.ndarray:
    return np.abs(arr.astype(np.int32) - np.asarray(color, dtype=np.int32)).sum(-1)


def _ocr_line(crop: np.ndarray, local_bg) -> str:
    d = dist(crop, local_bg)
    ink = np.clip(d * 2, 0, 255).astype(np.uint8)
    img = Image.fromarray(255 - ink)
    img = img.resize((img.width * 4, img.height * 4), Image.LANCZOS)
    img = ImageOps.expand(img, 16, fill=255)
    txt = pytesseract.image_to_string(img, config=f"--psm 7 {NUM_WHITELIST}")
    return txt.strip()


def parse_number(text: str):
    t = text.replace(" ", "").strip()
    if not t:
        return None, "unreadable"
    if ":" in t:
        return None, "timer"
    if "%" in t:
        return None, "percent"
    if re.fullmatch(r"-?\d{1,3}(,\d{3})+(\.\d+)?", t):
        t = t.replace(",", "")
    if not re.fullmatch(r"-?\d+(\.\d+)?", t):
        return None, "unreadable"
    return float(t), "tick"


def _decimals(text: str) -> int:
    t = text.replace(",", "")
    return len(t.split(".")[1]) if "." in t else 0


# ---------------------------------------------------------------- axis

def _text_lines(ink: np.ndarray, x_off: int) -> list[tuple]:
    """Group glyph-sized ink blobs into horizontal text lines: (x0, x1, y0, y1, n_glyphs)."""
    lab, _ = ndimage.label(ink, structure=np.ones((3, 3)))
    glyphs = []
    for sl in ndimage.find_objects(lab):
        h, w = sl[0].stop - sl[0].start, sl[1].stop - sl[1].start
        if 6 <= h <= 40 and w <= 1.3 * h + 2:
            glyphs.append([sl[1].start + x_off, sl[1].stop + x_off, sl[0].start, sl[0].stop])
    glyphs.sort()
    lines = []
    for g in glyphs:
        gh, gy = g[3] - g[2], (g[2] + g[3]) / 2
        for ln in lines:
            lh = ln[3] - ln[2]
            if abs(gy - (ln[2] + ln[3]) / 2) < 0.35 * lh and abs(gh - lh) <= 0.35 * lh + 1 and 0 <= g[0] - ln[1] < 1.2 * lh:
                ln[1], ln[2], ln[3], ln[4] = g[1], min(ln[2], g[2]), max(ln[3], g[3]), ln[4] + 1
                break
        else:
            lines.append([g[0], g[1], g[2], g[3], 1])
    return [tuple(l) for l in lines if l[4] >= 3]


def find_axis_labels(arr: np.ndarray, bg) -> list[dict]:
    H, W = arr.shape[:2]
    x0 = int(W * 0.62)
    ink_all = dist(arr, bg) > 60
    lines = _text_lines(ink_all[:, x0:], x0)
    if len(lines) < 2:
        return []
    # the price axis is the largest column of left- or right-aligned text lines at the right
    best = []
    for edge in (0, 1):
        for ref in lines:
            col = [l for l in lines if abs(l[edge] - ref[edge]) <= 6]
            if len(col) > len(best) or (len(col) == len(best) and col and min(c[0] for c in col) > min(c[0] for c in best)):
                best = col
    col = best
    # a minus sign or narrow leading glyph is not glyph-sized: walk left while the line's rows still hold ink
    lefts = []
    for wl, _, wt, wb, _n in col:
        x = int(wl)
        while x > W * 0.55 and ink_all[wt:wb, x - 4:x].any():
            x -= 1
        lefts.append(x)
    xl = max(int(min(lefts)) - 3, int(W * 0.55))

    region = arr[:, xl:]
    ink = dist(region, bg) > 60
    # drop border lines that run the full height
    cov = ink.mean(0)
    ink[:, cov > 0.6] = False
    rows = ink.any(1)
    labels = []
    y = 0
    while y < H:
        if not rows[y]:
            y += 1
            continue
        y1 = y
        while y1 < H and rows[y1]:
            y1 += 1
        h = y1 - y
        if 5 <= h <= 60:
            cols = np.where(ink[y:y1].any(0))[0]
            bx0, bx1 = xl + cols.min(), xl + cols.max() + 1
            crop = arr[max(0, y - 2):min(H, y1 + 2), max(0, bx0 - 3):min(W, bx1 + 3)]
            local_bg = background(crop)
            is_badge = np.abs(local_bg - bg).sum() > 60
            text = _ocr_line(crop, local_bg)
            value, kind = parse_number(text)
            if is_badge:
                kind = "badge"
            # snap the label centre to an ink-weighted centre of its glyphs
            sub = ink[y:y1, cols.min():cols.max() + 1] if not is_badge else None
            yc = (y + y1 - 1) / 2 if sub is None else y + (np.arange(h) @ sub.sum(1)) / max(sub.sum(), 1)
            labels.append({
                "text": text, "value": value, "kind": kind, "decimals": _decimals(text) if value is not None else None,
                "y": round(float(yc), 2), "bbox": [int(bx0), int(y), int(bx1), int(y1)],
                "used": False, "residual_px": None,
            })
        y = y1
    return labels


def calibrate(labels: list[dict], pane_h: int) -> Calibration:
    ticks = [l for l in labels if l["kind"] == "tick"]
    if sum(1 for l in labels if l["kind"] == "percent") >= 2:
        raise ReadIssue("unsupported", "This chart uses a percentage scale. Switch the price scale to regular (not %) and upload again.")
    if len({l["value"] for l in ticks}) < 3:
        raise ReadIssue("retake", "Include the price numbers on the right.",
                        f"only {len({l['value'] for l in ticks})} readable price labels found")

    def ransac(vals):
        best = None
        n = len(ticks)
        for i in range(n):
            for j in range(i + 1, n):
                yi, yj = ticks[i]["y"], ticks[j]["y"]
                if abs(yj - yi) < 8 or vals[i] == vals[j]:
                    continue
                a = (vals[j] - vals[i]) / (yj - yi)
                b = vals[i] - a * yi
                inl = [k for k in range(n) if abs((vals[k] - b) / a - ticks[k]["y"]) <= 2.5]
                ys = [ticks[k]["y"] for k in inl]
                score = (len({vals[k] for k in inl}), max(ys) - min(ys))
                if best is None or score > best[0]:
                    best = (score, a, inl)
        return best

    vals = [t["value"] for t in ticks]
    best = ransac(vals)
    lin_n = best[0][0] if best else 0
    if lin_n < max(3, 0.75 * len(set(vals))) and all(v > 0 for v in vals):
        lb = ransac([math.log(v) for v in vals])
        if lb and lb[0][0] >= 4 and lb[0][0] > lin_n:
            raise ReadIssue("unsupported", "This chart uses a logarithmic price scale. Turn off 'Log scale' and upload again.")
    if best is None or best[0][0] < 3:
        raise ReadIssue("retake", "Include the price numbers on the right.",
                        "printed price labels do not agree on one linear scale")
    (_, spread), a, inl = best
    if a > 0:
        raise ReadIssue("unsupported", "This chart's price scale is inverted. Turn off 'Invert scale' and upload again.")
    if spread < pane_h * 0.25:
        raise ReadIssue("retake", "Include the price numbers on the right.", "consistent labels are too close together")
    # check for log scale: evenly stepped values but unevenly spaced pixels
    ys = np.array([ticks[k]["y"] for k in inl])
    vs = np.array([vals[k] for k in inl])
    A = np.vstack([ys, np.ones_like(ys)]).T
    (a, b), *_ = np.linalg.lstsq(A, vs, rcond=None)
    res_px = (vs - (a * ys + b)) / a
    rms = float(np.sqrt(np.mean(res_px ** 2)))
    for k, r in zip(inl, res_px):
        ticks[k]["used"] = True
        ticks[k]["residual_px"] = round(float(r), 2)
    for t in ticks:
        if not t["used"]:
            t["kind"] = "rejected"
            t["residual_px"] = round(float((t["value"] - b) / a - t["y"]), 1)
    decs = [ticks[k]["decimals"] for k in inl]
    dec = max(set(decs), key=decs.count)
    steps = np.diff(np.sort(np.unique(vs)))
    return Calibration(a=float(a), b=float(b), rms_px=rms, decimals=dec, tick_step=float(steps.min()))


# ---------------------------------------------------------------- pane

def find_pane(arr, bg, plot_right: int, labels, cal: Calibration) -> tuple[int, int]:
    """Main candle pane = band between full-width separator lines that holds the calibrated labels."""
    H = arr.shape[0]
    region = arr[:, :plot_right]
    nonbg = dist(region, bg) > 30
    cov = nonbg.mean(1)
    used_ys = [l["y"] for l in labels if l["used"]]

    def is_gridline(y):  # gridlines sit on price-step multiples, even where the label is hidden
        steps = cal.price(y) / cal.tick_step
        return abs(steps - round(steps)) * cal.tick_step / cal.px_price <= 2.5

    seps = [y for y in range(H) if cov[y] > 0.97 and not is_gridline(y)]
    mid = float(np.median(used_ys))
    top, bot = 0, H
    for y in seps:
        if y < mid:
            top = max(top, y + 1)
        else:
            bot = min(bot, y)
    return top, bot


# ---------------------------------------------------------------- candles

def _hue_kind(c) -> str | None:
    """Only clearly green (incl. teal) or clearly red candles carry a known meaning."""
    r, g, b = (float(v) for v in c)
    if g > r + 30 and g >= b - 40:
        return "bull"
    if r > g + 40 and r > b + 40 and g < 0.5 * r:
        return "bear"
    return None


def extract_candles(arr, bg, x_right: int, top: int, bot: int, cal: Calibration, reading: Reading):
    region = arr[top:bot, :x_right]
    H, W = region.shape[:2]
    nonbg = dist(region, bg) > 40
    # gridlines: rows/columns mostly covered by one flat colour
    row_cov, col_cov = nonbg.mean(1), nonbg.mean(0)
    grid_px = np.zeros_like(nonbg)
    grid_px[row_cov > 0.5, :] = True
    grid_px[:, col_cov > 0.5] = True
    grid_colors = region[grid_px & nonbg]
    cand = nonbg.copy()
    if len(grid_colors):
        gq = (grid_colors // 24).reshape(-1, 3).astype(np.int32)
        gk = gq[:, 0] * 10000 + gq[:, 1] * 100 + gq[:, 2]
        gmode = grid_colors[gk == np.bincount(gk - gk.min()).argmax() + gk.min()].mean(0)
        cand &= dist(region, gmode) > 40

    px = region[cand]
    if len(px) < 200:
        raise ReadIssue("retake", "Zoom out to show more completed candles.", "almost no candle pixels found")
    q = (px // 32).astype(np.int32)
    keys = q[:, 0] * 64 + q[:, 1] * 8 + q[:, 2]
    counts = np.bincount(keys, minlength=512)
    order = np.argsort(counts)[::-1]
    colors = []
    for k in order[:12]:
        if counts[k] < 0.05 * len(px):
            break
        c = px[keys == k].mean(0)
        if all(np.abs(c - o).sum() > 60 for o in colors):
            colors.append(c)
        if len(colors) == 2:
            break
    if not colors:
        raise ReadIssue("retake", "Upload a standard candlestick chart.", "no dominant candle colours")

    dists = np.stack([dist(region, c) for c in colors])
    cid = dists.argmin(0)
    mask = cand & (dists.min(0) < 70)
    lab, n = ndimage.label(mask, structure=np.ones((3, 3)))
    objs = ndimage.find_objects(lab)
    comps = []
    for i, sl in enumerate(objs):
        h = sl[0].stop - sl[0].start
        w = sl[1].stop - sl[1].start
        if h < 2 and w < 2:
            continue
        if sl[1].stop >= W - 1 and w < 12:
            continue  # cut by the price axis: a price badge's edge, not a candle
        sub = lab[sl] == i + 1
        comps.append({"sl": sl, "w": w, "h": h, "sub": sub, "fill": sub.mean(), "id": i + 1})
    if len(comps) < 20:
        raise ReadIssue("unsupported" if len(comps) <= 3 else "retake",
                        "Upload a standard candlestick chart (not line, Renko or other styles)." if len(comps) <= 3
                        else "Zoom out to show more completed candles.",
                        f"{len(comps)} candle-like shapes")
    widths = np.array([c["w"] for c in comps])
    med_w = float(np.median(widths))
    if med_w < 3:
        raise ReadIssue("retake", "Zoom in so each candle is wider than a few pixels.", f"median candle width {med_w}")
    candles = []
    obstacles = [c for c in comps if c["w"] > med_w * 1.8 + 1 or (c["w"] >= 3 and c["h"] < 3 and c["w"] > med_w + 2)]

    def inside_obstacle(c):  # e.g. anti-aliased letters inside a BUY sticker
        (ys, xs) = c["sl"]
        return any(o["sl"][0].start - 2 <= ys.start and ys.stop <= o["sl"][0].stop + 2 and
                   o["sl"][1].start - 2 <= xs.start and xs.stop <= o["sl"][1].stop + 2 for o in obstacles)

    for c in comps:
        if any(c is o for o in obstacles) or inside_obstacle(c):
            continue
        if c["w"] < med_w * 0.5:
            continue  # stray specks / text fragments
        sub = c["sub"]
        y0, x0 = c["sl"][0].start, c["sl"][1].start
        colmask = sub.any(0)
        cols = np.where(colmask)[0]
        tops = np.array([np.argmax(sub[:, x]) for x in cols])
        bots = np.array([sub.shape[0] - 1 - np.argmax(sub[::-1, x]) for x in cols])
        k = max(1, len(cols) // 3)
        edge = np.r_[np.arange(k), np.arange(len(cols) - k, len(cols))]
        bt, bb = float(np.median(tops[edge])), float(np.median(bots[edge]))
        hi, lo = float(tops.min()), float(bots.max())
        colr = np.bincount(cid[y0:y0 + sub.shape[0], x0:x0 + sub.shape[1]][sub], minlength=len(colors)).argmax()
        candles.append({
            "x": x0 + (cols[0] + cols[-1]) / 2, "x0": int(x0 + cols[0]), "x1": int(x0 + cols[-1] + 1),
            "high_y": top + y0 + hi, "low_y": top + y0 + lo,
            "body_top_y": top + y0 + bt, "body_bot_y": top + y0 + bb,
            "color_id": int(colr),
        })
    candles.sort(key=lambda c: c["x"])
    if len(candles) < 20:
        raise ReadIssue("retake", "Zoom out to show more completed candles.", f"only {len(candles)} candles read")

    spacing = float(np.median(np.diff([c["x"] for c in candles])))
    gaps = [(candles[i - 1]["x"], candles[i]["x"]) for i in range(1, len(candles))
            if candles[i]["x"] - candles[i - 1]["x"] > spacing * 1.8]
    for g0, g1 in gaps:
        if any(ob["sl"][1].start < g1 and ob["sl"][1].stop > g0 for ob in obstacles):
            raise ReadIssue("retake", "Move the drawing or sticker that covers part of the candles, then upload again.",
                            "an object hides candles")
    if gaps:
        raise ReadIssue("retake", "Move the toolbar or drawing covering part of the candles, then upload again.",
                        f"{len(gaps)} gaps in the candle sequence")
    if obstacles:
        reading.warnings.append("Ignored a non-candle object (sticker, text or drawing) on the chart.")

    # direction: colour meaning must be identifiable
    kinds = [_hue_kind(c) for c in colors]
    if len(colors) == 2 and set(kinds) == {"bull", "bear"}:
        bull_id = kinds.index("bull")
        reading.direction_method = "standard green/red colours"
    else:
        bull_id = _direction_by_continuity(candles, len(colors))
        if bull_id is None:
            raise ReadIssue("retake", "Use standard green (up) and red (down) candle colours, then upload again.",
                            "candle colour meaning could not be identified")
        reading.direction_method = "custom colours, identified from open-to-previous-close continuity"
    reading.candle_colors = {"bull": [int(v) for v in colors[bull_id]],
                             "bear": [int(v) for v in colors[1 - bull_id]] if len(colors) == 2 else None}

    out = []
    for i, c in enumerate(candles):
        bull = c["color_id"] == bull_id
        bt, bb = c["body_top_y"], c["body_bot_y"]
        if bb - bt <= 1.5:
            bull = None  # doji: body too thin to tell direction
        o_y, c_y = (bb, bt) if bull else (bt, bb)
        if bull is None:
            o_y = c_y = (bt + bb) / 2
        out.append({
            "i": i, "x": round(c["x"], 1), "x0": c["x0"], "x1": c["x1"],
            "o": cal.price(o_y), "h": cal.price(c["high_y"]), "l": cal.price(c["low_y"]), "c": cal.price(c_y),
            "y": {"o": o_y, "h": c["high_y"], "l": c["low_y"], "c": c_y},
            "dir": "bull" if bull else ("bear" if bull is False else "doji"),
            "confirmed": True,
        })
    out[-1]["confirmed"] = False  # rightmost candle: completion cannot be verified from a screenshot
    reading.pane = {"top": top, "bottom": bot, "right": x_right, "spacing": round(spacing, 2),
                    "candle_width": med_w}
    return out


def _direction_by_continuity(candles, ncolors):
    if ncolors != 2:
        return None
    errs = []
    for bull_id in (0, 1):
        e = 0.0
        prev_close = None
        for c in candles:
            bull = c["color_id"] == bull_id
            o, cl = (c["body_bot_y"], c["body_top_y"]) if bull else (c["body_top_y"], c["body_bot_y"])
            if prev_close is not None:
                e += abs(o - prev_close)
            prev_close = cl
        errs.append(e)
    lo, hi = min(errs), max(errs)
    if hi == 0 or lo > 0.4 * hi:
        return None
    return int(np.argmin(errs))


# ---------------------------------------------------------------- title

MARKET_PATTERNS = [
    ("XAUUSD", r"XAU\s*/?\s*USD|\bGOLD\b"), ("XAGUSD", r"XAG\s*/?\s*USD|\bSILVER\b"),
    ("EURUSD", r"EUR\s*/?\s*USD"), ("GBPUSD", r"GBP\s*/?\s*USD"), ("USDJPY", r"USD\s*/?\s*JPY"),
    ("GBPJPY", r"GBP\s*/?\s*JPY"), ("AUDUSD", r"AUD\s*/?\s*USD"), ("USDCAD", r"USD\s*/?\s*CAD"),
    ("BTCUSD", r"BTC\s*/?\s*USDT?"), ("ETHUSD", r"ETH\s*/?\s*USDT?"), ("SOLUSD", r"SOL\s*/?\s*USDT?"),
    ("BNBUSD", r"BNB\s*/?\s*USDT?"), ("SPX", r"S&P\s*500|\bSPX\b|\bUS500\b"),
    ("NDX", r"NASDAQ\s*-?\s*100|\bNDX\b|\bUS100\b|\bNAS100\b"), ("DJI", r"\bDOW\b|\bDJ[IL1|]\b|\bUS30\b"),  # OCR often reads DJI as "Djl"
    ("UKX", r"FTSE\s*100|\bUKX\b|\bUK100\b"), ("WTI", r"\bWTI\b|USOIL|CRUDE OIL WTI"),
    ("BRENT", r"BRENT|UKOIL"),
]
TF_PATTERNS = [("15M", r"\b15\s*(m|min)?\b"), ("30M", r"\b30\s*(m|min)?\b"), ("5M", r"\b5\s*(m|min)\b|[·•,]\s*5\b"),
               ("4H", r"\b4\s*h\b|\b240\b"), ("1H", r"\b1\s*h\b|\b60\b"), ("1D", r"\b1\s*D\b|[·•,]\s*D\b|\bDaily\b")]


def read_title(arr) -> tuple[str, str | None, str | None]:
    H, W = arr.shape[:2]
    crop = arr[:max(40, int(H * 0.12)), :int(W * 0.65)]
    img = Image.fromarray(crop).convert("L")
    if np.asarray(img).mean() < 128:
        img = ImageOps.invert(img)
    img = img.resize((img.width * 2, img.height * 2), Image.LANCZOS)
    text = pytesseract.image_to_string(img, config="--psm 6").strip()
    up = text.upper()
    market = next((m for m, p in MARKET_PATTERNS if re.search(p, up)), None)
    tf = next((t for t, p in TF_PATTERNS if re.search(p, text, re.I)), None)
    return text, market, tf


UNSUPPORTED_WORDS = [("HEIKIN", "Heikin-Ashi"), ("RENKO", "Renko")]


# ---------------------------------------------------------------- entry point

def read_chart(path_or_img, progress=lambda s: None) -> Reading:
    arr = load_rgb(path_or_img)
    H, W = arr.shape[:2]
    if W < 300 or H < 200:
        raise ReadIssue("retake", "Upload a larger screenshot: the image is too small to read prices.")
    bg = background(arr)
    theme = "dark" if bg.mean() < 128 else "light"
    r = Reading(width=W, height=H, theme=theme)

    progress("Reading price scale")
    r.title_text, r.detected_market, r.detected_timeframe = read_title(arr)
    for word, name in UNSUPPORTED_WORDS:
        if word in r.title_text.upper():
            raise ReadIssue("unsupported", f"This looks like a {name} chart. Switch to standard candles and upload again.")
    labels = find_axis_labels(arr, bg)
    r.labels = labels
    if not labels:
        raise ReadIssue("retake", "Include the price numbers on the right.", "no price axis found")
    axis_x = min(l["bbox"][0] for l in labels if l["kind"] in ("tick", "badge", "rejected", "timer", "unreadable"))
    cal = calibrate(labels, H)
    r.calibration = cal
    top, bot = find_pane(arr, bg, axis_x - 2, labels, cal)

    progress("Reading candles")
    r.candles = extract_candles(arr, bg, axis_x - 2, top, bot, cal, r)
    r.price_err = cal.px_price * 1.0 + cal.px_price * cal.rms_px
    # never show more precision than one pixel supports
    r.display_decimals = int(min(max(math.floor(-math.log10(cal.px_price)), 0), cal.decimals + 1))
    return r
