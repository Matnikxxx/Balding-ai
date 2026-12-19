"""Market-data sources for outcome tracking and backtests.

No licensed source is connected. Real tracking and real backtests stay switched off until the owner approves one
(see HANDOFF.md). `DemoSource` is FICTIONAL generated data, only for trying the backtest page in demo mode: its
results are labelled demo and never enter public accuracy. Tests use `MemorySource` with fixed fictional bars.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
import bisect
import io
import json
import re
import zipfile
import zlib

import numpy as np
from scipy.signal import lfilter

TF_MIN = {"1m": 1, "5M": 5, "15M": 15, "30M": 30, "1H": 60, "4H": 240, "1D": 1440}


@dataclass
class Bars:
    bars: list = field(default_factory=list)      # dicts: t (aware UTC bar start), o, h, l, c
    missing: list = field(default_factory=list)   # (start, end) ranges the source could not supply


def floor_time(t: datetime, tf: str) -> datetime:
    m = TF_MIN[tf]
    epoch = int(t.timestamp() // 60)
    return datetime.fromtimestamp((epoch - epoch % m) * 60, timezone.utc)


def aggregate(bars: list, tf: str) -> list:
    out = []
    for b in bars:
        t = floor_time(b["t"], tf)
        if out and out[-1]["t"] == t:
            o = out[-1]
            o["h"], o["l"], o["c"] = max(o["h"], b["h"]), min(o["l"], b["l"]), b["c"]
        else:
            out.append(dict(t=t, o=b["o"], h=b["h"], l=b["l"], c=b["c"]))
    return out


class Source:
    name = "none"
    label = ""
    demo = False
    live = False     # True only for a source that keeps receiving new prices (needed for forward tracking)
    base_tf = "1m"   # finest resolution available; used to settle same-candle stop/target order

    def base(self, market: str) -> str:
        return self.base_tf

    def base_bars(self, market: str, start: datetime, end: datetime) -> Bars:
        raise NotImplementedError

    def coverage(self, market: str):
        """(first, last) time available, or None if the market is not covered."""
        raise NotImplementedError

    def bars(self, market: str, tf: str, start: datetime, end: datetime) -> Bars:
        """Bars whose START is in [start, end). Only complete higher-timeframe bars are useful to callers."""
        b = self.base_bars(market, floor_time(start, tf), end)
        out = aggregate(b.bars, tf) if tf != self.base_tf else b.bars
        return Bars([x for x in out if start <= x["t"] < end], b.missing)


class MemorySource(Source):
    """Fixed bars handed in by a test. `licensed=True` lets tests exercise the real tracking path."""

    def __init__(self, data: dict, base_tf="1m", licensed=True, missing=None, name="test-fixture"):
        self.data, self.base_tf, self.demo, self.live, self.name = data, base_tf, not licensed, licensed, name
        self.label, self._missing = "Test fixture (fictional)", missing or {}

    def base_bars(self, market, start, end):
        rows = [b for b in self.data.get(market, []) if start <= b["t"] < end]
        miss = [(a, z) for a, z in self._missing.get(market, []) if a < end and z > start]
        return Bars(rows, miss)

    def coverage(self, market):
        rows = self.data.get(market)
        return (rows[0]["t"], rows[-1]["t"]) if rows else None


BASE_PRICE = {"XAUUSD": 2400.0, "XAGUSD": 30.0, "EURUSD": 1.08, "GBPUSD": 1.27, "USDJPY": 150.0, "GBPJPY": 190.0,
              "AUDUSD": 0.66, "USDCAD": 1.36, "BTCUSD": 60000.0, "ETHUSD": 3000.0, "SOLUSD": 150.0, "BNBUSD": 550.0,
              "SPX": 5500.0, "NDX": 19000.0, "DJI": 40000.0, "UKX": 8200.0, "WTI": 75.0, "BRENT": 80.0}


class DemoSource(Source):
    """FICTIONAL 5-minute random walk with trending regimes. Not market data."""
    name, label, demo, base_tf = "demo", "Fictional demo data (not real prices)", True, "5M"
    ANCHOR = datetime(2025, 1, 1, tzinfo=timezone.utc)

    @staticmethod
    @lru_cache(maxsize=4)
    def _series(market: str, n: int):
        seed = zlib.crc32(f"balding-demo:{market}".encode())  # stable across restarts
        rng, rng_d, rng_w = (np.random.default_rng([seed, k]) for k in range(3))  # separate streams: a longer
        drift = np.repeat(rng_d.normal(0, 0.00008, n // 300 + 1), 300)[:n]   # series keeps the same past
        ret = drift + rng.normal(0, 0.0005, n)
        logp = lfilter([1.0], [1.0, -0.9999], ret)   # slow pull back to the base price: no drift to absurd levels
        close = BASE_PRICE[market] * np.exp(logp)
        opn = np.concatenate([[BASE_PRICE[market]], close[:-1]])
        wick = np.abs(rng_w.normal(0, 0.00025, (n, 2))).T * close
        return opn, np.maximum(opn, close) + wick[0], np.minimum(opn, close) - wick[1], close

    def coverage(self, market):
        if market not in BASE_PRICE:
            return None
        return self.ANCHOR, floor_time(datetime.now(timezone.utc), "5M") - timedelta(minutes=5)

    def base_bars(self, market, start, end):
        cov = self.coverage(market)
        if not cov:
            return Bars()
        start, end = max(start, cov[0]), min(end, cov[1] + timedelta(minutes=5))
        i0 = int((start - self.ANCHOR).total_seconds() // 300)
        i1 = int((end - self.ANCHOR).total_seconds() // 300)
        if i1 <= i0:
            return Bars()
        o, h, l, c = self._series(market, int((cov[1] - self.ANCHOR).total_seconds() // 300) + 1)
        return Bars([dict(t=self.ANCHOR + timedelta(minutes=5 * i), o=float(o[i]), h=float(h[i]), l=float(l[i]),
                          c=float(c[i])) for i in range(i0, i1)])


def get_source(app):
    """The source for backtests: a test fixture, the owner's imported price files (real prices), fictional demo
    data (demo mode only), or None."""
    if app.config.get("DATA_SOURCE") is not None:
        return app.config["DATA_SOURCE"]
    csv = CsvSource(app.config["DATA"] / "prices")
    if csv.markets():
        return csv
    return DemoSource() if app.config.get("DEMO") else None


def tracking_source(app):
    """Forward accuracy needs a licensed source of real prices. Fictional data never tracks real signals."""
    s = get_source(app)
    return s if s is not None and s.live else None


# ------------------------------------------------------------------ owner-imported price files

def parse_prices(text: str, tz_offset_hours: float = 0.0) -> list:
    """Candles from an MT5 'Export bars' file or a plain CSV (time/date, open, high, low, close).
    Times are converted to UTC with the file's offset (MT5 exports broker server time, often UTC+2/+3)."""
    lines = [l for l in text.replace("\r", "").split("\n") if l.strip()]
    if not lines:
        raise ValueError("The file is empty.")
    delim = max("\t,;", key=lambda d: lines[0].count(d))
    rows = [[c.strip().strip('"') for c in l.split(delim)] for l in lines]
    head = [h.strip("<>").lower() for h in rows[0]]
    if any(h in head for h in ("open", "close")):
        rows = rows[1:]
    elif len(rows[0]) < 5:
        raise ValueError("Each line needs a time plus open, high, low and close.")
    else:  # no header: date[,time],open,high,low,close
        head = ["date", "time", "open", "high", "low", "close"] if ":" in rows[0][1] else ["time", "open", "high", "low", "close"]
    col = {k: head.index(k) for k in ("open", "high", "low", "close") if k in head}
    if len(col) < 4:
        raise ValueError("Could not find open, high, low and close columns.")
    tkey = next((k for k in ("time", "datetime", "timestamp", "date") if k in head), None)
    shift = timedelta(hours=tz_offset_hours)
    out = []
    for n, r in enumerate(rows, 2):
        try:
            if "date" in head and "time" in head and ":" in r[head.index("time")]:
                ts = f"{r[head.index('date')]} {r[head.index('time')]}"
            else:
                ts = r[head.index(tkey)]
            ts = ts.replace(".", "-") if ts[:4].isdigit() and ts[4:5] == "." else ts
            if len(ts) == 15 and ts[8] == " " and ts.replace(" ", "").isdigit():   # HistData ASCII: 20240102 170000
                ts = f"{ts[:4]}-{ts[4:6]}-{ts[6:8]} {ts[9:11]}:{ts[11:13]}:{ts[13:]}"
            if ts.replace(".", "").isdigit():
                v = float(ts)
                t = datetime.fromtimestamp(v / 1000 if v > 1e11 else v, timezone.utc)
            else:
                t = datetime.fromisoformat(ts.replace("Z", "+00:00").replace("T", " "))
                t = (t.replace(tzinfo=timezone.utc) if t.tzinfo is None else t.astimezone(timezone.utc)) - shift
            o, h, l, c = (float(r[col[k]]) for k in ("open", "high", "low", "close"))
        except (ValueError, IndexError, TypeError):
            raise ValueError(f"Line {n} could not be read: {lines[n - 1][:60]}")
        if not (h >= max(o, c) and l <= min(o, c) and l > 0):
            raise ValueError(f"Line {n}: high/low do not contain open/close.")
        out.append(dict(t=t, o=o, h=h, l=l, c=c))
    out.sort(key=lambda b: b["t"])
    return [b for i, b in enumerate(out) if i == 0 or b["t"] != out[i - 1]["t"]]


def interval_tf(bars: list) -> str:
    gaps = sorted(int((b["t"] - a["t"]).total_seconds() // 60) for a, b in zip(bars, bars[1:]))
    step = gaps[len(gaps) // 10]   # the common candle spacing (weekend/holiday gaps are larger)
    tf = next((k for k, v in TF_MIN.items() if v == step), None)
    if not tf:
        raise ValueError(f"Candles are {step} minutes apart; supported: 1, 5, 15, 30, 60, 240 or 1440 minutes.")
    return tf


class CsvSource(Source):
    """Real prices the owner exported from their own platform. Static files: used for backtests, not live tracking."""
    name, demo, live = "owner-files", False, False

    def __init__(self, folder):
        self.folder = Path(folder)

    def markets(self):
        return sorted(p.stem for p in self.folder.glob("*.json")) if self.folder.exists() else []

    @property
    def label(self):
        return "Real prices from the owner's imported files"

    def _load(self, market):
        f = self.folder / f"{market}.json"
        if not f.exists():
            return None
        return _load_json(str(f), f.stat().st_mtime)

    def base(self, market):
        d = self._load(market)
        return d["tf"] if d else "1m"

    def coverage(self, market):
        d = self._load(market)
        return (d["bars"][0]["t"], d["bars"][-1]["t"]) if d else None

    def base_bars(self, market, start, end):
        d = self._load(market)
        if not d:
            return Bars()
        ts = d["ts"]
        i0, i1 = bisect.bisect_left(ts, start), bisect.bisect_left(ts, end)
        return Bars(d["bars"][i0:i1])

    def bars(self, market, tf, start, end):
        b = self.base_bars(market, floor_time(start, tf), end)
        out = aggregate(b.bars, tf) if tf != self.base(market) else b.bars
        return Bars([x for x in out if start <= x["t"] < end])

    def info(self):
        out = []
        for m in self.markets():
            d = self._load(m)
            out.append({"market": m, "timeframe": d["tf"], "candles": len(d["bars"]), "from": d["bars"][0]["t"].isoformat(),
                        "to": d["bars"][-1]["t"].isoformat(), "file": d["file"], "tz_offset_hours": d["tz"]})
        return out


@lru_cache(maxsize=8)
def _load_json(path, mtime):
    raw = json.loads(Path(path).read_text())
    bars = [dict(t=datetime.fromtimestamp(t, timezone.utc), o=o, h=h, l=l, c=c) for t, o, h, l, c in raw["bars"]]
    return {"tf": raw["tf"], "bars": bars, "ts": [b["t"] for b in bars], "file": raw["file"], "tz": raw["tz"]}


HISTDATA_TZ = -5.0   # HistData.com times are EST without daylight saving, all year
MAX_UNZIPPED = 300 * 1024 * 1024


def is_histdata(name: str, text: str) -> bool:
    n = Path(name).name.upper()
    return n.startswith(("DAT_ASCII", "DAT_MT", "DAT_XLSX", "DAT_NT", "HISTDATA")) or bool(
        re.match(r"\d{8} \d{6};", text.lstrip()[:16]))


def read_files(files) -> list:
    """[(name, bytes)] -> [(name, text)]; zip archives (HistData downloads) are opened and their .csv/.txt price files read."""
    out = []
    for name, data in files:
        if data[:4] == b"PK\x03\x04":
            try:
                z = zipfile.ZipFile(io.BytesIO(data))
            except zipfile.BadZipFile:
                raise ValueError(f"{name}: the zip file is damaged.")
            members = [i for i in z.infolist() if i.filename.lower().endswith(".csv")] or \
                      [i for i in z.infolist() if i.filename.lower().endswith(".txt")]   # HistData adds a .txt report
            if sum(i.file_size for i in members) > MAX_UNZIPPED:
                raise ValueError(f"{name}: too large once unzipped.")
            out += [(i.filename, z.read(i).decode("utf-8-sig")) for i in members]
        else:
            out.append((name, data.decode("utf-8-sig")))
    if not out:
        raise ValueError("No price file found (expected .csv, or a .zip containing one).")
    return out


def import_prices(folder, market: str, files, tz_offset_hours=None) -> dict:
    """Validate and store one market's candles. files = [(name, bytes)]; .zip allowed. New candles are merged into
    that market's existing prices (same time: the new file wins). tz_offset_hours=None: HistData files -5, others 0."""
    bars = []
    texts = read_files(files)
    for name, text in texts:
        tz = tz_offset_hours if tz_offset_hours is not None else (HISTDATA_TZ if is_histdata(name, text) else 0.0)
        try:
            bars += parse_prices(text, tz)
        except ValueError as e:
            raise ValueError(f"{Path(name).name}: {e}")
    folder = Path(folder)
    old = CsvSource(folder)._load(market)
    if old and bars and old["tf"] == interval_tf(sorted(bars, key=lambda b: b["t"])):
        new_t = {b["t"] for b in bars}
        bars += [b for b in old["bars"] if b["t"] not in new_t]
    bars.sort(key=lambda b: b["t"])
    bars = [b for i, b in enumerate(bars) if i == 0 or b["t"] != bars[i - 1]["t"]]
    if len(bars) < 200:
        raise ValueError(f"Only {len(bars)} candles. Export at least 200 (more is better).")
    tf = interval_tf(bars)
    folder.mkdir(parents=True, exist_ok=True)
    names = ", ".join(Path(n).name for n, _ in texts)
    (folder / f"{market}.json").write_text(json.dumps({
        "tf": tf, "file": (names if len(names) <= 80 else names[:77] + "..."), "tz": tz_offset_hours,
        "bars": [[int(b["t"].timestamp()), b["o"], b["h"], b["l"], b["c"]] for b in bars]}))
    return {"market": market, "timeframe": tf, "candles": len(bars), "from": bars[0]["t"].isoformat(),
            "to": bars[-1]["t"].isoformat(), "merged": bool(old)}
