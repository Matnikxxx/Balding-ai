"""Market-data sources for outcome tracking and backtests.

No licensed source is connected. Real tracking and real backtests stay switched off until the owner approves one
(see HANDOFF.md). `DemoSource` is FICTIONAL generated data, only for trying the backtest page in demo mode: its
results are labelled demo and never enter public accuracy. Tests use `MemorySource` with fixed fictional bars.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from functools import lru_cache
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
    base_tf = "1m"   # finest resolution available; used to settle same-candle stop/target order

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
        self.data, self.base_tf, self.demo, self.name = data, base_tf, not licensed, name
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
    """The source for backtests: a test fixture, fictional demo data (demo mode only), or None (nothing licensed)."""
    if app.config.get("DATA_SOURCE") is not None:
        return app.config["DATA_SOURCE"]
    return DemoSource() if app.config.get("DEMO") else None


def tracking_source(app):
    """Forward accuracy needs a licensed source of real prices. Fictional data never tracks real signals."""
    s = get_source(app)
    return s if s is not None and not s.demo else None
