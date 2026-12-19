"""Independent outcome tracking of published signals, and accuracy statistics.

Fill policy (documented in STRATEGY.md):
- The entry is a limit order at the signal's entry price. Only candles that START after publication count.
- Target touched before the entry fills: EXPIRED ("target reached before entry"), never a win.
- Stop and target (or entry and target) inside the same candle: the order is unknown. Finer candles are used
  when the source has them; at the finest resolution it stays AMBIGUOUS. The favourable outcome is never picked.
- Win = +planned RR. Loss = -1R, or worse if the candle opened beyond the stop (gap).
- Horizon 7 days: never filled -> EXPIRED; still open -> EXPIRED, marked at the last close.
- Missing source data inside the window -> INCOMPLETE DATA (not an ordinary expiry).
"""
from __future__ import annotations

import json
import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from . import marketdata
from .models import CanonicalSignal, Scan, SiteSetting, aware, db, now

HORIZON = timedelta(days=7)
FINAL = {"WIN", "LOSS", "EXPIRED", "AMBIGUOUS", "INCOMPLETE_DATA"}
STATES = ["UNVERIFIED", "WAITING", "OPEN", "WIN", "LOSS", "EXPIRED", "AMBIGUOUS", "INCOMPLETE_DATA"]
PUBLIC_MIN, PERSONAL_MIN = 10, 5   # resolved signals needed before a percentage is shown


# ------------------------------------------------------------------ pure engine

def new_state():
    return {"status": "WAITING", "filled_at": None, "closed_at": None, "r": None, "reason": None, "last": None}


def advance(st: dict, d: dict, bars: list, finer=None, horizon_end=None) -> dict:
    """d: direction, entry, sl, tp (floats). bars: chronological, all starting after publication.
    finer(bar) -> finer bars for that candle, or None at the finest resolution."""
    long = d["direction"] == "LONG"
    e, sl, tp = d["entry"], d["sl"], d["tp"]
    risk = abs(e - sl)
    hits_e = (lambda b: b["l"] <= e) if long else (lambda b: b["h"] >= e)
    hits_sl = (lambda b: b["l"] <= sl) if long else (lambda b: b["h"] >= sl)
    hits_tp = (lambda b: b["h"] >= tp) if long else (lambda b: b["l"] <= tp)
    opens_past = (lambda b, lvl: b["o"] <= lvl) if long else (lambda b, lvl: b["o"] >= lvl)

    def close(b, status, r, reason=None):
        st.update(status=status, closed_at=b["t"].isoformat(), r=None if r is None else round(r, 2), reason=reason)

    def loss(b):
        exit_ = b["o"] if opens_past(b, sl) else sl   # gap through the stop: worse exit
        close(b, "LOSS", -abs(exit_ - e) / risk)

    def unknown(b, why):
        sub = finer(b) if finer else None
        if sub:  # replay this candle at the finer resolution; conflicts there stay AMBIGUOUS
            advance(st, d, sub, None, horizon_end)
            return
        close(b, "AMBIGUOUS", None, why)

    for b in bars:
        if st["status"] in FINAL:
            break
        if horizon_end and b["t"] >= horizon_end:
            break
        st["last"] = b["c"]
        if st["status"] == "WAITING":
            if not hits_e(b):
                if hits_tp(b):
                    close(b, "EXPIRED", None, "Target reached before the entry filled.")
                continue
            if opens_past(b, e):  # filled at the open; the rest of the candle follows
                st.update(status="OPEN", filled_at=b["t"].isoformat())
                if hits_sl(b) and hits_tp(b):
                    unknown(b, "Stop and target were both touched in the fill candle; order unknown.")
                elif hits_sl(b):
                    loss(b)
                elif hits_tp(b):
                    close(b, "WIN", abs(tp - e) / risk)
                continue
            if hits_tp(b):  # entry and target in one candle: which came first is unknown
                unknown(b, "Entry and target were both touched in one candle; order unknown.")
                continue
            st.update(status="OPEN", filled_at=b["t"].isoformat())
            if hits_sl(b):  # price passes the entry on the way to the stop
                loss(b)
            continue
        # OPEN
        if hits_sl(b) and hits_tp(b):
            unknown(b, "Stop and target were both touched in one candle; order unknown.")
        elif hits_sl(b):
            loss(b)
        elif hits_tp(b):
            close(b, "WIN", abs(tp - e) / risk)
    return st


def expire(st: dict, d: dict, at: datetime) -> dict:
    if st["status"] == "WAITING":
        st.update(status="EXPIRED", closed_at=at.isoformat(), r=None, reason="Entry not filled within 7 days.")
    elif st["status"] == "OPEN":
        risk = abs(d["entry"] - d["sl"])
        move = (st["last"] - d["entry"]) if d["direction"] == "LONG" else (d["entry"] - st["last"])
        st.update(status="EXPIRED", closed_at=at.isoformat(), r=round(move / risk, 2),
                  reason="Still open after 7 days; marked at the last close.")
    return st


# ------------------------------------------------------------------ canonical signals

def _tf_minutes(tf):
    return marketdata.TF_MIN[tf]


def link_scan(scan: Scan, res: dict, demo: bool):
    """Attach a LONG/SHORT scan to its canonical signal (creating one if this setup is new)."""
    raw = res["raw"]
    err = raw.get("err") or 0.0
    pub = aware(scan.created_at)
    window = timedelta(minutes=max(60, 4 * _tf_minutes(scan.timeframe)))
    near = lambda a, b: abs(float(a) - float(b)) <= 2 * err + 1e-12
    for c in CanonicalSignal.query.filter(
            CanonicalSignal.market == scan.market, CanonicalSignal.timeframe == scan.timeframe,
            CanonicalSignal.direction == res["decision"], CanonicalSignal.strategy_version == res["strategy_version"],
            CanonicalSignal.demo.is_(demo), CanonicalSignal.published_at >= (pub - window).replace(tzinfo=None)).all():
        if near(c.entry, raw["entry"]) and near(c.sl, raw["sl"]) and near(c.tp, raw["tp"]):
            scan.canonical_id = c.id   # same setup: one prediction, not one per customer
            return c
    c = CanonicalSignal(
        id=uuid.uuid4().hex, strategy_version=res["strategy_version"], market=scan.market, timeframe=scan.timeframe,
        direction=res["decision"], entry=raw["entry"], sl=raw["sl"], tp=raw["tp"], rr=res["rr"], score=res["score"],
        last_price=raw.get("last"), price_err=err, published_at=scan.created_at, first_scan_id=scan.id,
        evidence_json=json.dumps({"why": res["why"], "evidence": [{"label": x["label"], "text": x["text"]} for x in res["evidence"]],
                                  "entry": res["entry"], "sl": res["sl"], "tp": res["tp"]}),
        demo=demo, status="UNVERIFIED",
        status_reason="Demo chart: never tracked." if demo else "Waiting for a licensed market-data source.")
    db.session.add(c)
    scan.canonical_id = c.id
    return c


def _check_current(c: CanonicalSignal, src) -> str | None:
    """None if the source price at upload time matches the chart's last price; else why it cannot be tracked."""
    pub = aware(c.published_at)
    near = src.bars(c.market, src.base(c.market), pub - timedelta(minutes=30), pub + timedelta(minutes=1)).bars
    if not near:
        return "The data source has no price at the upload time."
    p, last = near[-1]["c"], float(c.last_price) if c.last_price is not None else None
    if last is None:
        return "The chart's last price was not recorded."
    tol = max(3 * (c.price_err or 0), 0.001 * abs(p))
    if abs(p - last) > tol:
        return (f"The chart's last price ≈{last:.6g} differs from the source ≈{p:.6g} at upload time: the screenshot "
                "was not current or uses a different price feed, so it is not a forward prediction.")
    return None


def catch_up(app, at: datetime | None = None) -> dict:
    """Process ALL unchecked completed candles for every open signal, oldest signal first, from its checkpoint."""
    at = at or datetime.now(timezone.utc)
    src = marketdata.tracking_source(app)
    if src is None:
        out = {"ok": False, "checked": 0, "reason": "No licensed market-data source is connected. Signals stay UNVERIFIED."}
        _save_run(out, at)
        return out
    todo = (CanonicalSignal.query.filter(CanonicalSignal.demo.is_(False))
            .filter(CanonicalSignal.status.in_(["UNVERIFIED", "WAITING", "OPEN"]))
            .order_by(CanonicalSignal.published_at).all())
    n = 0
    for c in todo:
        if c.status == "UNVERIFIED" and c.checked_until is not None:
            continue  # decided: not trackable
        pub = aware(c.published_at)
        cur = marketdata.floor_time(at, src.base(c.market))  # bars starting before this are complete
        if c.checked_until is None:
            why = _check_current(c, src)
            c.source = src.name
            if why:
                c.status, c.status_reason, c.checked_until = "UNVERIFIED", why, c.published_at
                n += 1
                continue
            c.status, c.status_reason = "WAITING", None
            start = marketdata.floor_time(pub, src.base(c.market)) + timedelta(minutes=marketdata.TF_MIN[src.base(c.market)])
        else:
            start = aware(c.checked_until)
        hz = pub + HORIZON
        end = min(cur, hz)
        if end > start:
            got = src.bars(c.market, src.base(c.market), start, end)
            gap = min((a for a, _ in got.missing), default=None)
            st = _state(c)
            d = {"direction": c.direction, "entry": float(c.entry), "sl": float(c.sl), "tp": float(c.tp)}
            advance(st, d, [b for b in got.bars if gap is None or b["t"] < gap], None, hz)
            if gap is not None and st["status"] not in FINAL:
                st.update(status="INCOMPLETE_DATA", reason=f"The data source is missing prices from {max(gap, start):%Y-%m-%d %H:%M} UTC.")
            elif end >= hz and st["status"] not in FINAL:
                expire(st, d, hz)
            _apply(c, st)
            c.checked_until = end.replace(tzinfo=None)
        n += 1
        c.updated_at = now()
    db.session.commit()
    out = {"ok": True, "checked": n, "source": src.label}
    _save_run(out, at)
    return out


def _state(c):
    return {"status": c.status, "filled_at": c.filled_at and aware(c.filled_at).isoformat(),
            "closed_at": c.closed_at and aware(c.closed_at).isoformat(), "r": c.realized_r, "reason": c.status_reason,
            "last": float(c.last_close) if c.last_close is not None else None}


def _apply(c, st):
    c.status, c.status_reason, c.realized_r = st["status"], st["reason"], st["r"]
    c.filled_at = datetime.fromisoformat(st["filled_at"]).replace(tzinfo=None) if st["filled_at"] else None
    c.closed_at = datetime.fromisoformat(st["closed_at"]).replace(tzinfo=None) if st["closed_at"] else None
    c.fill_price = c.entry if c.filled_at else None
    c.last_close = st["last"]


def _save_run(out, at):
    for k, v in (("tracker_last_run", at.isoformat()), ("tracker_last_result", json.dumps(out))):
        row = db.session.get(SiteSetting, k) or SiteSetting(key=k)
        row.value = v[:300]
        db.session.add(row)
    if out.get("ok"):
        row = db.session.get(SiteSetting, "tracker_last_ok") or SiteSetting(key="tracker_last_ok")
        row.value = at.isoformat()
        db.session.add(row)
    db.session.commit()


# ------------------------------------------------------------------ accuracy

def summarize(signals, min_resolved: int) -> dict:
    def group(rows):
        counts = {s: 0 for s in STATES}
        for c in rows:
            counts[c.status] += 1
        wins, losses = counts["WIN"], counts["LOSS"]
        resolved = wins + losses
        done = [c for c in rows if c.status in ("WIN", "LOSS", "EXPIRED") and c.realized_r is not None and c.filled_at]
        return {"signals": len(rows), "counts": counts, "wins": wins, "losses": losses, "resolved": resolved,
                "win_rate": round(100 * wins / resolved, 1) if resolved >= min_resolved else None,
                "planned_rr": round(sum(c.rr for c in rows) / len(rows), 2) if rows else None,
                "realized_r": round(sum(c.realized_r for c in done) / len(done), 2) if done else None,
                "realized_r_count": len(done)}
    by_m, by_tf = defaultdict(list), defaultdict(list)
    for c in signals:
        by_m[c.market].append(c)
        by_tf[c.timeframe].append(c)
    return {"min_resolved": min_resolved, "all": group(signals),
            "by_market": {k: group(v) for k, v in sorted(by_m.items())},
            "by_timeframe": {k: group(v) for k, v in by_tf.items()}}


def public_accuracy():
    rows = CanonicalSignal.query.filter(CanonicalSignal.demo.is_(False)).all()
    out = summarize(rows, PUBLIC_MIN)
    for k in ("tracker_last_ok", "tracker_last_run"):
        row = db.session.get(SiteSetting, k)
        out[k] = row.value if row else None
    return out


def personal_accuracy(user_id: int):
    ids = {cid for (cid,) in db.session.query(Scan.canonical_id).filter(Scan.user_id == user_id,
                                                                        Scan.canonical_id.isnot(None)).distinct()}
    rows = CanonicalSignal.query.filter(CanonicalSignal.id.in_(ids)).all() if ids else []
    real = [c for c in rows if not c.demo]
    out = summarize(real, PERSONAL_MIN)
    out["demo_excluded"] = len(rows) - len(real)
    best = None
    for key, grp in list(out["by_market"].items()) + list(out["by_timeframe"].items()):
        if grp["resolved"] >= PERSONAL_MIN and (best is None or grp["win_rate"] > best[1]["win_rate"]):
            best = (key, grp)
    out["best"] = {"group": best[0], "wins": best[1]["wins"], "resolved": best[1]["resolved"]} if best else None
    return out
