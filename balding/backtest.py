"""Backtests: re-draw the chart as it looked at each decision time (past candles only, scale from visible candles),
read it with the SAME screenshot reader and strategy customers use, then track outcomes with the same fill rules.
2 credits per completed run (also when it finds no signals); refunded once if the run fails."""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import uuid
from types import SimpleNamespace
from datetime import datetime, timedelta, timezone

from flask import Blueprint, abort, current_app, g, jsonify, request

from . import auth, marketdata, money, ops, pipeline, synth, tracking
from .models import Backtest, aware, db, now

bp = Blueprint("backtest", __name__, url_prefix="/api/backtests")
PRICE = 2
PERIODS = [30, 60, 90, 180, 365]
WARMUP = 120       # candles drawn on each chart (also the history before the first decision)
COOLDOWN = 10      # candles after a trade closes before the next one may open
ASSUMPTIONS = "Gross results: spread, fees and slippage are not modelled. R is simulated, not rand profit."


def max_bars():
    return int(os.environ.get("BALDING_BACKTEST_MAX_BARS", "500"))


def coverage(src, market, tf, days, at=None):
    """What the source can actually supply. Shown BEFORE billing."""
    at = at or datetime.now(timezone.utc)
    cov = src.coverage(market) if src else None
    if not cov:
        return None
    base = marketdata.TF_MIN[src.base(market)]
    if marketdata.TF_MIN[tf] < base or marketdata.TF_MIN[tf] % base:
        return {"evaluated": 0, "note": f"The price data for this market is in {src.base(market)} candles; "
                                       f"it cannot build {tf} candles. Choose a higher timeframe."}
    m = timedelta(minutes=marketdata.TF_MIN[tf])
    end = marketdata.floor_time(min(at, cov[1] + m), tf)          # bars starting before end are complete
    want = end - timedelta(days=days)
    start = max(cov[0], want - WARMUP * m, end - (max_bars() + WARMUP + 2) * m)
    bars = src.bars(market, tf, start, end).bars
    first_eval = next((i for i, b in enumerate(bars) if i >= WARMUP and b["t"] >= want), None)
    if first_eval is None:
        return {"end": end.isoformat(), "fetch_start": start.isoformat(), "evaluated": 0, "warmup": len(bars),
                "note": "Not enough history from this source for this market and timeframe."}
    n = len(bars) - first_eval
    if n > max_bars():
        first_eval, n = len(bars) - max_bars(), max_bars()
    f, l = bars[first_eval]["t"], bars[-1]["t"] + m
    span = (l - f).total_seconds() / 86400
    truncated = span < days - 1
    return {"end": end.isoformat(), "fetch_start": start.isoformat(), "first_eval": first_eval, "evaluated": n,
            "warmup": first_eval, "from": f.isoformat(), "to": l.isoformat(), "days_covered": round(span, 1),
            "requested_days": days, "truncated": truncated, "source": src.label, "demo": src.demo,
            "note": (f"Requested {days} days; this run evaluates {n} {tf} candles = {span:.1f} days "
                     f"({f:%d %b %Y} – {l:%d %b %Y} UTC)" + (", shorter than requested." if truncated else "."))}


def quote(user, market, tf, days, mtf):
    src = marketdata.get_source(current_app)
    if src is None:
        return {"available": False, "reason": "No licensed historical data source is connected, so backtesting is "
                "switched off. It will open when the owner imports price files or connects an approved data provider."}
    cov = coverage(src, market, tf, days)
    if not cov or not cov["evaluated"]:
        return {"available": False, "reason": (cov or {}).get("note", "This source does not cover this market.")}
    free = user.scans_free()
    return {"available": True, "coverage": cov, "price": 0 if free else PRICE, "free": free, "balance": user.credits,
            "enough": free or user.credits >= PRICE, "assumptions": ASSUMPTIONS, "mtf": bool(mtf and pipeline.HTF.get(tf)),
            "label": "Included — 0 credits" if free else f"Backtest — {PRICE} credits"}


def _params(b):
    market, tf, days = b.get("market"), b.get("timeframe"), b.get("days")
    if market not in pipeline.MARKET_NAMES or tf not in pipeline.TIMEFRAMES or days not in PERIODS:
        return None
    return market, tf, days, bool(b.get("mtf"))


@bp.post("/quote")
@auth.login_required
def quote_view():
    p = _params(request.get_json(silent=True) or {})
    if not p:
        return jsonify(error="Choose a market, timeframe and period."), 400
    return jsonify(quote(g.user, *p))


@bp.post("")
@auth.login_required
def create():
    body = request.get_json(silent=True) or {}
    op = str(body.get("op_id") or "")[:40]
    if len(op) < 8:
        return jsonify(error="Missing operation id."), 400
    old = Backtest.query.filter_by(op_id=op).first()
    if old:  # double tap: same run, no second charge
        if old.user_id != g.user.id:
            abort(404)
        return jsonify(backtest_id=old.id), 200
    p = _params(body)
    if not p:
        return jsonify(error="Choose a market, timeframe and period."), 400
    q = quote(g.user, *p)
    if not q["available"]:
        return jsonify(error=q["reason"]), 409
    stop = ops.gate(g.user, q["coverage"]["evaluated"])
    if stop:
        return jsonify(error=stop), 503
    src = marketdata.get_source(current_app)
    bt = Backtest(id=uuid.uuid4().hex, op_id=op, user_id=g.user.id, market=p[0], timeframe=p[1], period_days=p[2],
                  mtf=q["mtf"], source=src.name, demo=src.demo, coverage_json=json.dumps(q["coverage"]),
                  total=q["coverage"]["evaluated"])
    db.session.add(bt)
    if q["price"]:
        try:
            money.change_credits(g.user.id, -q["price"], "backtest", f"backtest:{bt.id}", note=f"Backtest {p[0]} {p[1]}")
        except money.Refused:
            db.session.rollback()
            return jsonify(error=f"A backtest needs {PRICE} credits.", need_credits=True), 402
        bt.credits_charged = q["price"]
    bid = bt.id
    db.session.commit()
    start(bid)
    return jsonify(backtest_id=bid), 202


def start(bid):
    app = current_app._get_current_object()
    db.session.close()
    if app.config["INLINE"]:
        run(app, bid)
    else:
        threading.Thread(target=run, args=(app, bid), daemon=True).start()


def _decimals(p):
    return 1 if p >= 1000 else 2 if p >= 100 else 3 if p >= 10 else 4


def _render(bars, market, tf, path):
    ohlc = [{k: b[k] for k in "ohlc"} for b in bars]
    synth.render(ohlc, title=f"{market} · {tf}", decimals=_decimals(bars[-1]["c"])).save(path)


def run(app, bid):
    with app.app_context():
        bt = db.session.get(Backtest, bid)
        # plain copies: the database is touched only at checkpoints, so no lock is held while charts are read
        job = SimpleNamespace(market=bt.market, timeframe=bt.timeframe, mtf=bt.mtf, demo=bt.demo, source=bt.source,
                              progress=bt.progress, total=bt.total, state=bt.state_json, cov=json.loads(bt.coverage_json))
        db.session.rollback()
        t0, cpu = time.thread_time(), 0

        def save(**fields):
            db.session.query(Backtest).filter_by(id=bid).update(fields)
            db.session.commit()
        try:
            if os.environ.get("BALDING_SIMULATE_BACKTEST_FAIL") == "1":
                raise RuntimeError("simulated backtest failure")
            src = app.config.get("DATA_SOURCE") or marketdata.get_source(app)
            if src is None or src.name != job.source:
                raise RuntimeError("data source changed")
            cov = job.cov
            m = timedelta(minutes=marketdata.TF_MIN[job.timeframe])
            end = datetime.fromisoformat(cov["end"])
            bars = src.bars(job.market, job.timeframe, datetime.fromisoformat(cov["fetch_start"]), end).bars
            first = cov["first_eval"]
            st = json.loads(job.state) if job.state else {"open": None, "cool": -1, "trades": []}
            finer = None
            base = src.base(job.market)
            if base != job.timeframe:
                finer = lambda b: src.bars(job.market, base, b["t"], b["t"] + m).bars or None
            htf = pipeline.HTF.get(job.timeframe) if job.mtf else None
            with tempfile.TemporaryDirectory() as tmp:
                for idx in range(job.progress, job.total):
                    k = first + idx
                    b = bars[k]
                    o = st["open"]
                    if o:  # one open trade per market: follow it, no new decisions meanwhile
                        tr = o["state"]
                        tracking.advance(tr, o["d"], [b], finer, datetime.fromisoformat(o["horizon"]))
                        if tr["status"] not in tracking.FINAL and b["t"] + m >= datetime.fromisoformat(o["horizon"]):
                            tracking.expire(tr, o["d"], datetime.fromisoformat(o["horizon"]))
                        if tr["status"] in tracking.FINAL:
                            st["trades"][-1].update(status=tr["status"], r=tr["r"], closed_at=tr["closed_at"],
                                                    filled_at=tr["filled_at"], reason=tr["reason"])
                            st["open"], st["cool"] = None, k + COOLDOWN
                    elif k > st["cool"]:
                        st = _decide(job, bars, k, m, htf, src, tmp, st)
                    if idx % 10 == 9 or idx == job.total - 1:  # checkpoint: a restart resumes here
                        cpu += int((time.thread_time() - t0) * 1000)
                        t0 = time.thread_time()
                        save(progress=idx + 1, state_json=json.dumps(st), cpu_ms=Backtest.cpu_ms + cpu)
                        cpu = 0
            cpu += int((time.thread_time() - t0) * 1000)
            save(report_json=json.dumps(report(st["trades"], job, cov)), status="done", finished_at=now(),
                 progress=job.total, cpu_ms=Backtest.cpu_ms + cpu)
        except Exception as e:
            db.session.rollback()
            app.logger.error("backtest %s failed: %s", bid, type(e).__name__)
            fail(bid, "The backtest could not finish.")


def _decide(bt, bars, k, m, htf, src, tmp, st):
    """Draw the chart as it looked when candle k closed (k is drawn as the still-forming candle) and read it."""
    window = bars[k - WARMUP + 1:k + 1]
    p = os.path.join(tmp, "c.png")
    _render(window, bt.market, bt.timeframe, p)
    htf_arg = None
    if bt.mtf:
        decided = bars[k]["t"] + m
        hm = timedelta(minutes=marketdata.TF_MIN[htf])
        hbars = src.bars(bt.market, htf, decided - WARMUP * hm, decided).bars   # HTF candles STARTED before decision
        cut = src.bars(bt.market, src.base(bt.market), marketdata.floor_time(decided - timedelta(seconds=1), htf), decided).bars
        if hbars and cut:  # the forming HTF candle is rebuilt only from candles already closed
            part = marketdata.aggregate(cut, htf)[-1]
            hbars = [x for x in hbars if x["t"] < part["t"]] + [part]
        if len(hbars) >= 60:
            hp = os.path.join(tmp, "h.png")
            _render(hbars[-WARMUP:], bt.market, htf, hp)
            htf_arg = {"path": hp, "upload_id": None, "same_session": True}
        else:
            htf_arg = {"path": None}
    res = pipeline.run(p, bt.market, bt.timeframe, lambda s: None, False, htf_arg)
    if res["decision"] in ("LONG", "SHORT"):
        raw = res["raw"]
        d = {"direction": res["decision"], "entry": raw["entry"], "sl": raw["sl"], "tp": raw["tp"]}
        decided = bars[k]["t"] + m
        st["open"] = {"d": d, "state": tracking.new_state(), "horizon": (decided + tracking.HORIZON).isoformat()}
        st["trades"].append({"at": decided.isoformat(), "direction": res["decision"], "entry": res["entry"], "sl": res["sl"],
                             "tp": res["tp"], "rr": res["rr"], "score": res["score"],
                             "mtf": (res.get("mtf") or {}).get("status"), "status": "WAITING", "r": None})
    return st


def report(trades, bt, cov):
    wins = [t for t in trades if t["status"] == "WIN"]
    losses = [t for t in trades if t["status"] == "LOSS"]
    resolved = len(wins) + len(losses)
    realized = [t for t in trades if t["r"] is not None and t["status"] in ("WIN", "LOSS", "EXPIRED") and t.get("filled_at")]
    curve, cum, peak, dd = [0.0], 0.0, 0.0, 0.0
    for t in realized:
        cum = round(cum + t["r"], 2)
        curve.append(cum)
        peak = max(peak, cum)
        dd = max(dd, peak - cum)
    bands = {}
    for name, lo, hi in (("60–74", 0, 75), ("75–89", 75, 90), ("90–100", 90, 101)):
        grp = [t for t in trades if lo <= t["score"] < hi]
        w = sum(t["status"] == "WIN" for t in grp)
        l_ = sum(t["status"] == "LOSS" for t in grp)
        bands[name] = {"signals": len(grp), "wins": w, "losses": l_, "win_rate": round(100 * w / (w + l_), 1) if w + l_ else None}
    return {"signals": len(trades), "wins": len(wins), "losses": len(losses),
            "pending": sum(t["status"] in ("WAITING", "OPEN") for t in trades),
            "unfilled_expired": sum(t["status"] == "EXPIRED" and not t.get("filled_at") for t in trades),
            "ambiguous": sum(t["status"] == "AMBIGUOUS" for t in trades),
            "win_rate": round(100 * len(wins) / resolved, 1) if resolved else None, "win_rate_denominator": resolved,
            "avg_planned_rr": round(sum(t["rr"] for t in trades) / len(trades), 2) if trades else None,
            "realized_r": round(sum(t["r"] for t in realized), 2), "avg_realized_r": round(sum(t["r"] for t in realized) / len(realized), 2) if realized else None,
            "max_drawdown_r": round(dd, 2), "equity_curve": curve, "bands": bands, "trades": trades,
            "assumptions": ASSUMPTIONS, "coverage": cov, "demo": bt.demo}


def fail(bid, error):
    bt = db.session.get(Backtest, bid)
    bt.status, bt.error, bt.finished_at = "failed", error, now()
    if bt.credits_charged and not bt.refunded:
        money.change_credits(bt.user_id, bt.credits_charged, "refund", f"backtest-refund:{bt.id}", note="Backtest refund")
        bt.refunded = True
        money.notify(bt.user_id, f"Your backtest did not finish. {bt.credits_charged} credits were refunded.")
    db.session.commit()


def recover(app):
    with app.app_context():
        ids = [b.id for b in Backtest.query.filter_by(status="running").all()]
    for bid in ids:  # resume from the last checkpoint
        if app.config["INLINE"]:
            run(app, bid)
        else:
            threading.Thread(target=run, args=(app, bid), daemon=True).start()


def bt_json(bt, full=True):
    out = {"id": bt.id, "status": bt.status, "market": bt.market, "market_name": pipeline.MARKET_NAMES[bt.market],
           "timeframe": bt.timeframe, "mtf": bt.mtf, "days": bt.period_days, "demo": bt.demo,
           "progress": bt.progress, "total": bt.total, "credits_charged": bt.credits_charged, "refunded": bt.refunded,
           "error": bt.error, "created_at": aware(bt.created_at).isoformat(), "coverage": json.loads(bt.coverage_json)}
    if full and bt.report_json:
        out["report"] = json.loads(bt.report_json)
    return out


@bp.get("/<bid>")
@auth.login_required
def get(bid):
    bt = db.session.get(Backtest, bid) or abort(404)
    if bt.user_id != g.user.id and not g.user.is_owner:
        abort(404)
    return jsonify(bt_json(bt))   # opening a saved report is free


@bp.get("")
@auth.login_required
def mine():
    rows = Backtest.query.filter_by(user_id=g.user.id).order_by(Backtest.created_at.desc()).limit(5).all()
    src = marketdata.get_source(current_app)
    return jsonify(backtests=[bt_json(b, False) for b in rows], periods=PERIODS, price=PRICE,
                   source=src.label if src else None, demo=bool(src and src.demo))
