"""Milestone D: outcome tracking, accuracy, backtests, owner operations, backups, recovery (acceptance 7, 11, 12, 13)."""
import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from balding import backtest, backup, marketdata, synth, tracking
from balding.app import create_app
from balding.models import Backtest, CanonicalSignal, CreditEntry, Scan, User, db
from conftest import Client, do_scan, make_owner
from test_c import batch_items, user_with_credits
from test_c import batch_images  # noqa: F401  (fixture)
from test_money import buy

LONG_OHLC = synth.scenario_long()
LONG = synth.render(LONG_OHLC)
WICK = synth.render(synth.scenario_wick_only())
T0 = datetime(2026, 1, 5, 10, 0, tzinfo=timezone.utc)
D = {"direction": "LONG", "entry": 1.0838, "sl": 1.0826, "tp": 1.0901}


def bar(i, o, h, l, c, base=T0, mins=1):
    return dict(t=base + timedelta(minutes=mins * i), o=o, h=h, l=l, c=c)


# ------------------------------------------------------------------ fill policy (pure engine)

def test_fill_then_target_is_a_win():
    st = tracking.advance(tracking.new_state(), D, [bar(0, 1.0845, 1.0846, 1.0836, 1.0840),   # fills
                                                    bar(1, 1.0840, 1.0905, 1.0839, 1.0900)])  # target
    assert st["status"] == "WIN" and st["r"] == round((1.0901 - 1.0838) / 0.0012, 2)


def test_target_before_entry_is_not_a_win():
    st = tracking.advance(tracking.new_state(), D, [bar(0, 1.0850, 1.0905, 1.0849, 1.0890),
                                                    bar(1, 1.0890, 1.0891, 1.0830, 1.0835)])
    assert st["status"] == "EXPIRED" and "before the entry" in st["reason"]


def test_unknown_order_stays_ambiguous_or_uses_finer_data():
    both = bar(0, 1.0850, 1.0905, 1.0836, 1.0870, mins=15)   # entry and target inside one 15M candle
    assert tracking.advance(tracking.new_state(), D, [both])["status"] == "AMBIGUOUS"
    fill_first = [bar(0, 1.0850, 1.0851, 1.0836, 1.0840), bar(1, 1.0840, 1.0905, 1.0839, 1.0870)]
    target_first = [bar(0, 1.0850, 1.0905, 1.0849, 1.0880), bar(1, 1.0880, 1.0881, 1.0836, 1.0840)]
    assert tracking.advance(tracking.new_state(), D, [both], lambda b: fill_first)["status"] == "WIN"
    assert tracking.advance(tracking.new_state(), D, [both], lambda b: target_first)["status"] == "EXPIRED"
    st = tracking.advance(tracking.new_state(), D, [bar(0, 1.0845, 1.0846, 1.0836, 1.0840),
                                                    bar(1, 1.0840, 1.0905, 1.0820, 1.0850)])  # stop + target
    assert st["status"] == "AMBIGUOUS"


def test_gap_through_stop_and_short_mirror_and_horizon():
    st = tracking.advance(tracking.new_state(), D, [bar(0, 1.0845, 1.0846, 1.0836, 1.0840),
                                                    bar(1, 1.0815, 1.0816, 1.0810, 1.0812)])
    assert st["status"] == "LOSS" and st["r"] < -1
    s = {"direction": "SHORT", "entry": 1.10, "sl": 1.11, "tp": 1.08}
    st = tracking.advance(tracking.new_state(), s, [bar(0, 1.095, 1.101, 1.094, 1.099), bar(1, 1.099, 1.10, 1.079, 1.08)])
    assert st["status"] == "WIN" and st["r"] == 2.0
    st = tracking.expire(tracking.advance(tracking.new_state(), D, [bar(0, 1.0850, 1.0860, 1.0845, 1.0850)]), D, T0)
    assert st["status"] == "EXPIRED" and "not filled" in st["reason"]
    st = tracking.advance(tracking.new_state(), D, [bar(0, 1.0845, 1.0846, 1.0836, 1.0844)])
    st = tracking.expire(st, D, T0)
    assert st["status"] == "EXPIRED" and st["r"] == round((1.0844 - 1.0838) / 0.0012, 2)


# ------------------------------------------------------------------ forward tracking through the real flow

def path_bars(start, last, legs):
    """Minute bars from `start`: flat at `last` for 30 min, then straight legs to each (minutes, price)."""
    out, p, t = [], last, start
    for _ in range(30):
        out.append(dict(t=t, o=p, h=p + 0.00005, l=p - 0.00005, c=p))
        t += timedelta(minutes=1)
    for n, target in legs:
        for k in range(n):
            q = p + (target - p) / (n - k)
            out.append(dict(t=t, o=p, h=max(p, q) + 0.00002, l=min(p, q) - 0.00002, c=q))
            p, t = q, t + timedelta(minutes=1)
    return out


@pytest.fixture()
def live_app(tmp_path):
    """A non-demo app (real-signal path) with a fixture source standing in for a licensed provider."""
    a = create_app(tmp_path / "data", run_jobs_inline=True, demo=False)
    make_owner(a)
    return a


def long_scan(app, c):
    s = do_scan(c, LONG)
    assert s["result"]["decision"] == "LONG"
    with app.app_context():
        sc = db.session.get(Scan, s["id"])
        return s, db.session.get(CanonicalSignal, sc.canonical_id)


def test_forward_tracking_checkpoint_and_restart(live_app, tmp_path):
    o = Client(live_app)
    o.login("owner")
    s, c = long_scan(live_app, o)
    assert c.status == "UNVERIFIED" and "licensed" in c.status_reason
    assert o.post("/api/admin/tracker/catch-up").json["ok"] is False          # no source: nothing invented
    pub = c.published_at.replace(tzinfo=timezone.utc)
    last, entry, tp = float(c.last_price), float(c.entry), float(c.tp)
    bars = path_bars(pub - timedelta(minutes=30), last, [(60, entry - 0.0002), (120, tp + 0.0003)])
    live_app.config["DATA_SOURCE"] = marketdata.MemorySource({"EURUSD": bars})
    with live_app.app_context():
        tracking.catch_up(live_app, at=pub + timedelta(minutes=70))         # filled, not yet at target
        c1 = db.session.get(CanonicalSignal, c.id)
        assert c1.status == "OPEN" and c1.checked_until is not None
    # restart: the checkpoint survives and the next run continues from it
    app2 = create_app(tmp_path / "data", run_jobs_inline=True, demo=False)
    app2.config["DATA_SOURCE"] = live_app.config["DATA_SOURCE"]
    with app2.app_context():
        tracking.catch_up(app2, at=pub + timedelta(hours=4))
        c2 = db.session.get(CanonicalSignal, c.id)
        assert c2.status == "WIN" and c2.realized_r == pytest.approx(c.rr, abs=0.05)
    assert o.get("/api/history").json["history"][0]["outcome"] == "WIN"
    acc = Client(live_app).get("/api/accuracy").json
    assert acc["all"]["wins"] == 1 and acc["all"]["win_rate"] is None     # 1 < 10 resolved: no percentage


def test_screenshot_not_current_is_not_a_prediction(live_app):
    o = Client(live_app)
    o.login("owner")
    s, c = long_scan(live_app, o)
    pub = c.published_at.replace(tzinfo=timezone.utc)
    bars = path_bars(pub - timedelta(minutes=30), float(c.tp) + 0.01, [(30, float(c.tp) + 0.02)])  # price moved on
    live_app.config["DATA_SOURCE"] = marketdata.MemorySource({"EURUSD": bars})
    with live_app.app_context():
        tracking.catch_up(live_app, at=pub + timedelta(hours=2))
        c1 = db.session.get(CanonicalSignal, c.id)
        assert c1.status == "UNVERIFIED" and "not current" in c1.status_reason


def test_missing_data_is_incomplete_not_expired(live_app):
    o = Client(live_app)
    o.login("owner")
    s, c = long_scan(live_app, o)
    pub = c.published_at.replace(tzinfo=timezone.utc)
    bars = path_bars(pub - timedelta(minutes=30), float(c.last_price), [(600, float(c.last_price) + 0.0005)])
    gap = [(pub + timedelta(hours=2), pub + timedelta(hours=3))]
    live_app.config["DATA_SOURCE"] = marketdata.MemorySource({"EURUSD": bars}, missing={"EURUSD": gap})
    with live_app.app_context():
        tracking.catch_up(live_app, at=pub + timedelta(hours=8))
        assert db.session.get(CanonicalSignal, c.id).status == "INCOMPLETE_DATA"


def test_same_setup_from_many_customers_is_one_signal(live_app):
    a, _ = user_with_credits(live_app, "ann", 3)
    b, _ = user_with_credits(live_app, "ben", 3)
    s1, c1 = long_scan(live_app, a)
    s2, c2 = long_scan(live_app, b)
    assert c1.id == c2.id
    with live_app.app_context():
        assert CanonicalSignal.query.count() == 1 and Scan.query.filter_by(canonical_id=c1.id).count() == 2


def test_accuracy_threshold_and_exclusions(live_app):
    with live_app.app_context():
        def sig(status, demo=False, market="EURUSD", r=None):
            db.session.add(CanonicalSignal(id=uuid.uuid4().hex, strategy_version="smc-1.0.0", market=market,
                                           timeframe="15M", direction="LONG", entry=1, sl=0.9, tp=1.2, rr=2.0, score=80,
                                           published_at=datetime(2026, 1, 1), first_scan_id="x", evidence_json="{}",
                                           demo=demo, status=status, realized_r=r,
                                           filled_at=datetime(2026, 1, 1) if r is not None else None))
        for _ in range(6):
            sig("WIN", r=2.0)
        for _ in range(3):
            sig("LOSS", r=-1.0)
        for _ in range(5):
            sig("WIN", demo=True, r=2.0)   # demo: never public
        sig("AMBIGUOUS")
        db.session.commit()
        a = tracking.public_accuracy()
        assert a["all"]["signals"] == 10 and a["all"]["resolved"] == 9 and a["all"]["win_rate"] is None
        assert a["all"]["counts"]["AMBIGUOUS"] == 1
        sig("LOSS", r=-1.0)
        db.session.commit()
        a = tracking.public_accuracy()
        assert a["all"]["win_rate"] == 60.0 and a["all"]["resolved"] == 10   # 6 / (6 + 4)
        assert a["all"]["realized_r"] == round((12 - 4) / 10, 2)
        assert a["by_market"]["EURUSD"]["win_rate"] == 60.0
    # backtests and journals live in other tables and are never read by public_accuracy
    assert Client(live_app).get("/api/accuracy").json["all"]["signals"] == 11


# ------------------------------------------------------------------ backtests

@pytest.fixture()
def bt_app(tmp_path, monkeypatch):
    monkeypatch.setenv("BALDING_BACKTEST_MAX_BARS", "12")
    a = create_app(tmp_path / "data", run_jobs_inline=True, demo=True)
    make_owner(a)
    return a


def run_bt(c, expect=202, **kw):
    body = {"market": "EURUSD", "timeframe": "1H", "days": 30, "op_id": uuid.uuid4().hex, **kw}
    r = c.post("/api/backtests", json=body)
    assert r.status_code == expect, r.json
    return r


def test_backtest_unavailable_without_data(tmp_path):
    a = create_app(tmp_path / "data", run_jobs_inline=True, demo=False)
    c, _ = user_with_credits(a, "zoe", 5)
    q = c.post("/api/backtests/quote", json={"market": "EURUSD", "timeframe": "1H", "days": 30}).json
    assert q["available"] is False and "No licensed" in q["reason"]
    assert run_bt(c, expect=409) and c.me()["credits"] == 5


def test_backtest_billing_coverage_and_privacy(bt_app, monkeypatch):
    c, uid = user_with_credits(bt_app, "kim", 5)
    q = c.post("/api/backtests/quote", json={"market": "EURUSD", "timeframe": "1H", "days": 365}).json
    cov = q["coverage"]
    assert q["price"] == 2 and cov["evaluated"] == 12 and cov["truncated"] and "shorter than requested" in cov["note"]
    monkeypatch.setenv("BALDING_SIMULATE_BACKTEST_FAIL", "1")
    bid = run_bt(c).json["backtest_id"]
    r = c.get(f"/api/backtests/{bid}").json
    assert r["status"] == "failed" and r["refunded"] and c.me()["credits"] == 5     # failed -> refunded once
    with bt_app.app_context():
        backtest.fail(bid, "again")
        assert db.session.get(User, uid).credits == 5
    monkeypatch.delenv("BALDING_SIMULATE_BACKTEST_FAIL")
    op = uuid.uuid4().hex
    bid = run_bt(c, op_id=op).json["backtest_id"]
    assert c.post("/api/backtests", json={"market": "EURUSD", "timeframe": "1H", "days": 30, "op_id": op}).status_code == 200
    r = c.get(f"/api/backtests/{bid}").json
    assert r["status"] == "done" and r["credits_charged"] == 2 and c.me()["credits"] == 3   # charged even with 0 signals
    rep = r["report"]
    assert rep["equity_curve"][0] == 0 and "Gross" in rep["assumptions"] and rep["demo"]
    assert c.get(f"/api/backtests/{bid}").json["report"] == rep and c.me()["credits"] == 3   # reopening is free
    other, _ = user_with_credits(bt_app, "lee", 0)
    assert other.get(f"/api/backtests/{bid}").status_code == 404
    assert run_bt(other, expect=402).json["need_credits"]
    o = Client(bt_app)
    o.login("owner")
    assert o.post("/api/backtests/quote", json={"market": "EURUSD", "timeframe": "1H", "days": 30}).json["price"] == 0


def test_backtest_uses_no_future_data(bt_app, monkeypatch):
    seen = []
    real = backtest._render

    def spy(bars, market, tf, path):
        seen.append((tf, bars[-1]))
        real(bars, market, tf, path)
    monkeypatch.setattr(backtest, "_render", spy)
    o = Client(bt_app)
    o.login("owner")
    o.post("/api/settings", json={"mtf_enabled": True})
    bid = run_bt(o, mtf=True).json["backtest_id"]
    with bt_app.app_context():
        bt = db.session.get(Backtest, bid)
        cov = json.loads(bt.coverage_json)
        src = marketdata.DemoSource()
        bars = src.bars("EURUSD", "1H", datetime.fromisoformat(cov["fetch_start"]), datetime.fromisoformat(cov["end"])).bars
    prim = [b for tf, b in seen if tf == "1H"]
    htf = [b for tf, b in seen if tf == "4H"]
    assert prim and len(htf) == len(prim)
    for p, h in zip(prim, htf):
        k = next(i for i, x in enumerate(bars) if x["t"] == p["t"])
        assert p == bars[k]                            # the chart ends at the decision candle
        assert h["c"] == p["c"] and h["t"] <= p["t"]   # forming 4H candle built only from closed 1H data
    for t in json.loads(bt.report_json)["trades"]:
        if t.get("filled_at"):
            assert t["filled_at"] >= t["at"]           # no fill before the decision time


def test_backtest_resumes_from_checkpoint_after_restart(bt_app, tmp_path):
    c, uid = user_with_credits(bt_app, "max", 4)
    bid = run_bt(c).json["backtest_id"]
    with bt_app.app_context():
        bt = db.session.get(Backtest, bid)
        done_report = bt.report_json
        bt.status, bt.progress, bt.report_json = "running", 10, None   # as if the server died at the checkpoint
        db.session.commit()
    app2 = create_app(tmp_path / "data", run_jobs_inline=True, demo=True)
    with app2.app_context():
        bt = db.session.get(Backtest, bid)
        assert bt.status == "done" and bt.report_json
        assert db.session.get(User, uid).credits == 2
        assert CreditEntry.query.filter_by(op_id=f"backtest:{bid}").count() == 1
    assert json.loads(done_report)["coverage"] == json.loads(bt.report_json)["coverage"]


# ------------------------------------------------------------------ acceptance test 7, end to end

def test_7_full_money_walk(bt_app, batch_images):
    c = Client(bt_app)
    c.register("walker")
    owner_c = Client(bt_app)
    owner_c.login("owner")
    assert c.me()["credits"] == 0
    o = buy(c, owner_c, "STARTER")
    assert c.me()["credits"] == 10
    assert owner_c.post(f"/api/admin/orders/{o['id']}/approve", json={"bank_txn_ref": "AGAIN-1"}).status_code == 409
    assert c.me()["credits"] == 10
    assert do_scan(c, WICK)["result"]["decision"] == "NO_TRADE" and c.me()["credits"] == 10
    s = do_scan(c, LONG)
    assert s["result"]["decision"] == "LONG" and c.me()["credits"] == 9
    c.get(f"/api/scans/{s['id']}")
    assert c.me()["credits"] == 9
    items = batch_items(c, batch_images)
    assert c.post("/api/batches", json={"timeframe": "15M", "items": items, "op_id": uuid.uuid4().hex}).status_code == 202
    assert c.me()["credits"] == 4
    import os
    os.environ["BALDING_SIMULATE_BACKTEST_FAIL"] = "1"
    try:
        run_bt(c)
    finally:
        del os.environ["BALDING_SIMULATE_BACKTEST_FAIL"]
    assert c.me()["credits"] == 4
    bid = run_bt(c).json["backtest_id"]
    assert c.get(f"/api/backtests/{bid}").json["status"] == "done" and c.me()["credits"] == 2


# ------------------------------------------------------------------ owner operations

def test_pause_and_daily_limit(app, owner):
    c, _ = user_with_credits(app, "pat", 5)
    assert c.get("/api/admin/ops").status_code == 403
    assert owner.post("/api/admin/ops", json={"paused": True}).json["paused"]
    from io import BytesIO
    from conftest import png
    up = c.post("/api/uploads", data={"image": (BytesIO(png(LONG)), "c.png")}, content_type="multipart/form-data").json
    r = c.post("/api/scans", json={"upload_id": up["upload_id"], "market": "EURUSD", "timeframe": "15M"})
    assert r.status_code == 503 and "paused" in r.json["error"] and c.me()["credits"] == 5
    assert do_scan(owner, LONG)["status"] == "done"            # the owner can still test
    owner.post("/api/admin/ops", json={"paused": False, "daily_limit": 2})   # owner's scan already used 1
    assert do_scan(c, WICK)["status"] == "done"
    r = c.post("/api/scans", json={"upload_id": up["upload_id"], "market": "EURUSD", "timeframe": "15M"})
    assert r.status_code == 503 and "limit" in r.json["error"]
    ops = owner.get("/api/admin/ops").json
    assert ops["today"]["scans"] == 2 and ops["today"]["cpu_seconds"] > 0 and "None connected" in ops["metered_providers"]
    assert owner.post("/api/admin/ops", json={"daily_limit": -1}).status_code == 400


def test_readiness_names_missing_dependencies(app, owner):
    checks = {c["item"]: c for c in owner.get("/api/admin/readiness").json["checks"]}
    assert checks["Password-reset email"]["status"] == "blocked"
    assert checks["Licensed market data (accuracy + backtests)"]["status"] == "blocked"
    assert checks["Demo mode"]["status"] == "blocked" and checks["HTTPS"]["status"] == "blocked"
    assert checks["Image reader (Tesseract)"]["status"] == "ok"


def test_backup_and_restore_round_trip(app, owner, tmp_path):
    c, uid = user_with_credits(app, "rob", 7)
    s = do_scan(c, LONG)
    data = app.config["DATA"]
    arc = backup.backup(data, tmp_path / "bk")
    assert oct(arc.stat().st_mode)[-3:] == "600"
    with app.app_context():
        db.session.get(User, uid).credits = 999
        db.session.commit()
        db.session.remove()
        db.engine.dispose()
    aside = backup.restore(arc, data)
    assert aside.exists()
    app2 = create_app(data, run_jobs_inline=True, demo=True)
    c2 = Client(app2)
    c2.login("rob")
    assert c2.me()["credits"] == 6                                   # balance as at backup time
    assert c2.get(f"/api/uploads/{s['upload_id']}/image").status_code == 200   # private screenshot restored
    assert Client(app2).get(f"/api/uploads/{s['upload_id']}/image").status_code in (401, 404)


def test_13_restart_keeps_records_and_access(app, owner, tmp_path):
    c, uid = user_with_credits(app, "sue", 3)
    s = do_scan(c, LONG)
    other, _ = user_with_credits(app, "tom", 0)
    app2 = create_app(app.config["DATA"], run_jobs_inline=True, demo=True)
    c2, o2 = Client(app2), Client(app2)
    c2.login("sue")
    o2.login("tom")
    assert c2.me()["credits"] == 2 and c2.get("/api/history").json["history"][0]["id"] == s["id"]
    assert o2.get(f"/api/scans/{s['id']}").status_code == 404
    assert o2.get(f"/api/uploads/{s['upload_id']}/image").status_code == 404


# ------------------------------------------------------------------ owner-imported price files

def mt5_csv(n=400, step=60, start=datetime(2025, 3, 3, 2, 0)):
    """An MT5 'Export bars' file (tab separated, broker server time) built from the demo walk."""
    src = marketdata.DemoSource()
    s = start.replace(tzinfo=timezone.utc)
    bars = src.bars("EURUSD", "1H", s, s + timedelta(minutes=step * n)).bars
    rows = ["<DATE>\t<TIME>\t<OPEN>\t<HIGH>\t<LOW>\t<CLOSE>\t<TICKVOL>\t<VOL>\t<SPREAD>"]
    rows += [f"{b['t']:%Y.%m.%d}\t{b['t']:%H:%M:%S}\t{b['o']:.5f}\t{b['h']:.5f}\t{b['l']:.5f}\t{b['c']:.5f}\t10\t0\t1" for b in bars]
    return "\n".join(rows), bars


def test_parse_price_formats_and_rejects_bad_files(tmp_path):
    text, bars = mt5_csv()
    got = marketdata.parse_prices(text, tz_offset_hours=2)
    assert len(got) == len(bars) and got[0]["t"] == bars[0]["t"] - timedelta(hours=2)   # server time -> UTC
    assert marketdata.interval_tf(got) == "1H"
    plain = "time,open,high,low,close\n" + "\n".join(f"{int(b['t'].timestamp())},{b['o']},{b['h']},{b['l']},{b['c']}" for b in bars)
    assert marketdata.parse_prices(plain)[5]["c"] == bars[5]["c"]
    with pytest.raises(ValueError, match="at least 200"):
        marketdata.import_prices(tmp_path, "EURUSD", [("x.csv", "\n".join(text.split("\n")[:50]).encode())])
    broken = text.replace(f"{bars[3]['h']:.5f}", "0.50000", 1)
    with pytest.raises(ValueError, match="high/low"):
        marketdata.parse_prices(broken)


def test_imported_prices_drive_backtests_not_live_tracking(tmp_path, monkeypatch):
    monkeypatch.setenv("BALDING_BACKTEST_MAX_BARS", "6")
    a = create_app(tmp_path / "data", run_jobs_inline=True, demo=False)
    o = make_owner(a) and Client(a)
    o.login("owner")
    text, _ = mt5_csv()
    from io import BytesIO
    up = lambda m, body: o.post("/api/admin/prices", data={"market": m, "tz": "2", "file": (BytesIO(body.encode()), "EURUSDH1.csv")},
                                content_type="multipart/form-data")
    assert up("NOPE", text).status_code == 400
    assert up("EURUSD", "junk").status_code == 400
    r = up("EURUSD", text).json
    assert r["timeframe"] == "1H" and r["candles"] == 400
    assert o.get("/api/admin/prices").json["files"][0]["market"] == "EURUSD"
    src = marketdata.get_source(a)
    assert src.label.startswith("Real prices") and not src.demo and marketdata.tracking_source(a) is None
    c, _ = user_with_credits(a, "ria", 5)
    q = c.post("/api/backtests/quote", json={"market": "EURUSD", "timeframe": "15M", "days": 30}).json
    assert q["available"] is False and "cannot build 15M" in q["reason"]
    q = c.post("/api/backtests/quote", json={"market": "EURUSD", "timeframe": "1H", "days": 30}).json
    assert q["available"] and q["coverage"]["evaluated"] == 6
    bid = run_bt(c).json["backtest_id"]
    r = c.get(f"/api/backtests/{bid}").json
    assert r["status"] == "done" and not r["report"]["demo"] and r["credits_charged"] == 2
    assert c.post("/api/backtests/quote", json={"market": "GBPUSD", "timeframe": "1H", "days": 30}).json["available"] is False
    assert o.c.delete("/api/admin/prices/EURUSD", headers={"X-CSRF-Token": o.csrf}).json["ok"] and marketdata.get_source(a) is None


def histdata_zip(month_bars, month):
    """A HistData.com 'Generic ASCII' M1 download: zip with DAT_ASCII_*.csv, EST times (UTC-5, no DST), no header."""
    import io, zipfile
    est = timedelta(hours=-5)
    body = "\n".join(f"{b['t'] + est:%Y%m%d %H%M%S};{b['o']:.6f};{b['h']:.6f};{b['l']:.6f};{b['c']:.6f};0" for b in month_bars)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(f"DAT_ASCII_EURUSD_M1_{month}.csv", body)
        z.writestr(f"DAT_ASCII_EURUSD_M1_{month}.txt", "HistData.com notes " * 100)
    return f"HISTDATA_COM_ASCII_EURUSD_M1{month}.zip", buf.getvalue()


def test_histdata_zips_merge_month_by_month(tmp_path):
    s = datetime(2025, 3, 3, tzinfo=timezone.utc)
    m1 = [dict(t=s + timedelta(minutes=i), o=1.1, h=1.1002, l=1.0998, c=1.1001) for i in range(600)]
    first, second = m1[:350], m1[300:]                      # overlapping months
    r = marketdata.import_prices(tmp_path, "EURUSD", [histdata_zip(first, "202503")])
    assert r["timeframe"] == "1m" and r["candles"] == 350 and r["from"] == s.isoformat()   # EST -> UTC automatically
    r = marketdata.import_prices(tmp_path, "EURUSD", [histdata_zip(second, "202504")])
    assert r["merged"] and r["candles"] == 600 and r["to"] == m1[-1]["t"].isoformat()
    src = marketdata.CsvSource(tmp_path)
    h = src.bars("EURUSD", "1H", s, s + timedelta(hours=10)).bars
    assert len(h) == 10 and h[0]["t"] == s
    with pytest.raises(ValueError, match="damaged"):
        marketdata.import_prices(tmp_path, "EURUSD", [("x.zip", b"PK\x03\x04junk")])
