"""Milestone C: Multi-Timeframe confirmation, Scan All 18 Markets, journal, calculator, public site, PWA."""
import io
import json
import uuid
from datetime import timedelta
from decimal import Decimal

import pytest

from balding import jobs, money, pipeline, site, synth
from balding.app import create_app
from balding.models import Batch, CreditEntry, Scan, Upload, User, db
from conftest import Client, do_scan, make_owner, png

ALL = [m for g in pipeline.MARKETS.values() for m, _ in g]
LONG = synth.scenario_long()


def chart(ohlc=LONG, title="EURUSD · 15 · FX"):
    return png(synth.render(ohlc, title=title))


def upload(c, data, check=False, filename="c.png"):
    r = c.post("/api/uploads", data={"image": (io.BytesIO(data), filename), **({"check": "1"} if check else {})},
               content_type="multipart/form-data")
    assert r.status_code == 200, r.json
    return r.json


def neutral_htf():
    """Contracting range ending at the primary chart's last price: readable, no completed break."""
    spec = []
    for a in [0.0060, 0.0050, 0.0040, 0.0030, 0.0022, 0.0016]:
        spec += [(5, +a, "norm"), (5, -a * 0.97, "norm")]
    h = synth.legs(0, spec, 3)
    sh = LONG[-1]["c"] - h[-1]["c"]
    return [{k: v + sh for k, v in b.items()} for b in h]


def user_with_credits(app, name, credits):
    c = Client(app)
    uid = c.register(name)["id"]
    if credits:
        with app.app_context():
            money.change_credits(uid, credits, "test", f"seed:{name}")
            db.session.commit()
    return c, uid


# ------------------------------------------------------------------ MTF

def mtf_scan(c, htf_bytes=None, tf="15M"):
    c.post("/api/settings", json={"mtf_enabled": True})
    p = upload(c, chart(title=f"EURUSD · {tf} · FX"))
    body = {"upload_id": p["upload_id"], "market": "EURUSD", "timeframe": tf}
    if htf_bytes:
        body["htf_upload_id"] = upload(c, htf_bytes)["upload_id"]
    r = c.post("/api/scans", json=body)
    assert r.status_code == 202, r.json
    return c.get(f"/api/scans/{r.json['scan_id']}").json


@pytest.mark.parametrize("trend,status,adj", [("up", "CONFIRMED", 10), ("down", "CONFLICT", -10)])
def test_mtf_confirm_and_conflict(owner, trend, status, adj):
    s = mtf_scan(owner, chart(synth.htf_of(LONG, trend), "EURUSD · 1H · FX"))
    r = s["result"]
    assert r["decision"] == "LONG" and s["mtf"]
    assert r["mtf"]["status"] == status and r["mtf"]["adjustment"] == adj
    assert r["mtf"]["htf_tf"] == "1H" and r["mtf"]["htf_break"]["shapes"]
    assert r["score"] == max(0, min(100, r["score_before_mtf"] + adj))  # applied once, clamped
    assert 0 <= r["score"] <= 100


def test_mtf_neutral(owner):
    r = mtf_scan(owner, chart(neutral_htf(), "EURUSD · 1H · FX"))["result"]
    assert r["mtf"]["status"] == "NEUTRAL" and r["mtf"]["adjustment"] == 0
    assert r["score"] == r["score_before_mtf"]


def test_mtf_not_verified_cases(owner, app):
    # missing second screenshot
    r = mtf_scan(owner)["result"]
    assert r["mtf"]["status"] == "NOT_VERIFIED" and "No 1H screenshot" in r["mtf"]["reason"]
    # wrong market on the second screenshot
    r = mtf_scan(owner, chart(synth.htf_of(LONG), "GBPUSD · 1H · FX"))["result"]
    assert r["mtf"]["status"] == "NOT_VERIFIED" and "GBPUSD" in r["mtf"]["reason"]
    # wrong timeframe on the second screenshot
    r = mtf_scan(owner, chart(synth.htf_of(LONG), "EURUSD · 4H · FX"))["result"]
    assert r["mtf"]["status"] == "NOT_VERIFIED" and "4H" in r["mtf"]["reason"]
    # last prices disagree: not taken at the same moment
    shifted = [{k: v + 0.0150 for k, v in b.items()} for b in synth.htf_of(LONG)]
    r = mtf_scan(owner, chart(shifted, "EURUSD · 1H · FX"))["result"]
    assert r["mtf"]["status"] == "NOT_VERIFIED" and "same moment" in r["mtf"]["reason"]
    for x in (r,):
        assert x["score"] == x["score_before_mtf"]
    # uploaded far apart in time
    owner.post("/api/settings", json={"mtf_enabled": True})
    p = upload(owner, chart())["upload_id"]
    h = upload(owner, chart(synth.htf_of(LONG), "EURUSD · 1H · FX"))["upload_id"]
    with app.app_context():
        up = db.session.get(Upload, h)
        up.created_at = up.created_at - timedelta(minutes=40)
        db.session.commit()
    sid = owner.post("/api/scans", json={"upload_id": p, "market": "EURUSD", "timeframe": "15M",
                                         "htf_upload_id": h}).json["scan_id"]
    r = owner.get(f"/api/scans/{sid}").json["result"]
    assert r["mtf"]["status"] == "NOT_VERIFIED" and "15 minutes" in r["mtf"]["reason"]


def test_mtf_daily_not_applicable_and_off(owner):
    r = mtf_scan(owner, tf="1D")["result"]
    assert r["mtf"]["status"] == "NOT_APPLICABLE"
    owner.post("/api/settings", json={"mtf_enabled": False})
    s = do_scan(owner, synth.render(LONG))
    assert not s["mtf"] and "mtf" not in s["result"]


def test_mtf_htf_upload_must_be_mine(app, owner):
    other, _ = user_with_credits(app, "mallory", 3)
    foreign = upload(other, chart(synth.htf_of(LONG), "EURUSD · 1H · FX"))["upload_id"]
    owner.post("/api/settings", json={"mtf_enabled": True})
    p = upload(owner, chart())["upload_id"]
    r = owner.post("/api/scans", json={"upload_id": p, "market": "EURUSD", "timeframe": "15M", "htf_upload_id": foreign})
    assert r.status_code == 404


# ------------------------------------------------------------------ Scan All

@pytest.fixture(scope="module")
def batch_images():
    """18 distinct fictional charts titled with each market. Most are NO TRADE (stop too wide)."""
    nt = synth.scenario_long(ob_low=1.0786)
    return {m: chart(LONG if m == "EURUSD" else nt, f"{m} · 15 · FX") for m in ALL}


def batch_items(c, images, skip=(), swap=None):
    items = []
    for m in ALL:
        if m in skip:
            continue
        data = images[swap[m]] if swap and m in swap else images[m]
        items.append({"market": m, "upload_id": upload(c, data, check=True)["upload_id"]})
    return items


def test_batch_precheck_before_payment(app, batch_images):
    c, uid = user_with_credits(app, "bob", 10)
    items = batch_items(c, batch_images, skip=("BRENT",), swap={"WTI": "XAUUSD"})
    items.append({"market": "WTI", "upload_id": items[0]["upload_id"]})  # assigned twice
    r = c.post("/api/batches/precheck", json={"timeframe": "15M", "items": items}).json
    issues = {(p["market"], p["issue"]) for p in r["problems"]}
    assert not r["ok"] and r["price"] == 5 and r["enough"]
    assert any(m == "BRENT" and "Missing" in i for m, i in issues)
    assert any(m == "WTI" and "Gold" in i for m, i in issues)           # screenshot shows another market
    assert any(m == "WTI" and "Two screenshots" in i for m, i in issues)
    r = c.post("/api/batches", json={"timeframe": "15M", "items": items, "op_id": uuid.uuid4().hex})
    assert r.status_code == 400
    assert c.me()["credits"] == 10  # nothing charged for a failed check
    # wrong timeframe detected
    r = c.post("/api/batches/precheck", json={"timeframe": "1H", "items": batch_items(c, batch_images)}).json
    assert any("shows 15M" in p["issue"] for p in r["problems"])


def test_batch_charges_5_once_even_if_no_trade(app, batch_images):
    c, uid = user_with_credits(app, "carol", 7)
    items = batch_items(c, batch_images)
    pre = c.post("/api/batches/precheck", json={"timeframe": "15M", "items": items}).json
    assert pre["ok"], pre["problems"]
    op = uuid.uuid4().hex
    r = c.post("/api/batches", json={"timeframe": "15M", "items": items, "op_id": op})
    assert r.status_code == 202
    again = c.post("/api/batches", json={"timeframe": "15M", "items": items, "op_id": op})  # double tap
    assert again.status_code == 200 and again.json["batch_id"] == r.json["batch_id"]
    b = c.get(f"/api/batches/{r.json['batch_id']}").json
    assert b["status"] == "done" and b["checked"] == 18 and b["progress"] == "18 of 18 checked"
    assert b["credits_charged"] == 5 and c.me()["credits"] == 2  # 7 - 5, no per-signal charge
    assert len(b["signals"]) + len(b["no_trade"]) + len(b["failures"]) == 18
    assert [s["score"] for s in b["signals"]] == sorted([s["score"] for s in b["signals"]], reverse=True)
    item = c.get(f"/api/scans/{b['signals'][0]['scan_id'] if b['signals'] else b['no_trade'][0]['scan_id']}").json
    assert item["batch_id"] == b["id"] and item["credits_used"] == 0
    with app.app_context():
        assert CreditEntry.query.filter_by(user_id=uid, kind="batch").count() == 1
    # restart: batch marked running again with queued items resumes without charging again
    with app.app_context():
        bb = db.session.get(Batch, b["id"])
        bb.status = "running"
        for s in Scan.query.filter_by(batch_id=b["id"]).limit(3).all():
            s.status, s.result_json, s.decision = "queued", None, None
        db.session.commit()
    app2 = create_app(app.config["DATA"], run_jobs_inline=True, demo=True)
    with app2.app_context():
        assert db.session.get(Batch, b["id"]).status == "done"
        assert Scan.query.filter_by(batch_id=b["id"], status="done").count() == 18
        assert db.session.get(User, uid).credits == 2


def test_batch_blocked_below_5_and_owner_free(app, owner, batch_images):
    c, _ = user_with_credits(app, "dave", 4)
    items = batch_items(c, batch_images)
    pre = c.post("/api/batches/precheck", json={"timeframe": "15M", "items": items}).json
    assert pre["ok"] and not pre["enough"]
    r = c.post("/api/batches", json={"timeframe": "15M", "items": items, "op_id": uuid.uuid4().hex})
    assert r.status_code == 402 and c.me()["credits"] == 4
    with app.app_context():
        assert Batch.query.count() == 0
    items = batch_items(owner, batch_images)
    pre = owner.post("/api/batches/precheck", json={"timeframe": "15M", "items": items}).json
    assert pre["price"] == 0 and pre["label"] == "Included — 0 credits"


def test_batch_crash_refunds_once(app, batch_images, monkeypatch):
    c, uid = user_with_credits(app, "erin", 5)
    items = batch_items(c, batch_images)
    monkeypatch.setenv("BALDING_SIMULATE_BATCH_CRASH", "1")
    bid = c.post("/api/batches", json={"timeframe": "15M", "items": items, "op_id": uuid.uuid4().hex}).json["batch_id"]
    b = c.get(f"/api/batches/{bid}").json
    assert b["status"] == "failed" and b["refunded"] and c.me()["credits"] == 5
    with app.app_context():
        jobs.fail_batch(bid, "again")  # a second failure path must not refund twice
        assert db.session.get(User, uid).credits == 5
        assert CreditEntry.query.filter_by(op_id=f"batch-refund:{bid}").count() == 1


# ------------------------------------------------------------------ journal

def signal_scan(c):
    s = do_scan(c, synth.render(LONG))
    assert s["result"]["decision"] == "LONG"
    return s


def test_journal_levels_read_only_and_maths(owner, app):
    s = signal_scan(owner)
    r = owner.post("/api/journal", json={"scan_id": s["id"]})
    assert r.status_code == 201
    e = r.json["entry"]
    assert owner.post("/api/journal", json={"scan_id": s["id"]}).status_code == 200  # one entry per signal
    sig = dict(e["signal"])
    entry, sl = Decimal(sig["entry"].replace(",", "")), Decimal(sig["sl"].replace(",", ""))
    risk = entry - sl
    u = owner.post(f"/api/journal/{e['id']}", json={"decision": "taken", "state": "closed",
                                                    "fill_entry": str(entry), "fill_exit": str(entry + 2 * risk),
                                                    "signal": {"entry": "1", "sl": "2"}, "sig_entry": "9",
                                                    "emotion": "Patient", "exit_reason": "TP"}).json["entry"]
    assert u["signal"] == sig  # scanner levels cannot be edited
    assert u["achieved_r"] == 2.0 and u["result"] == "win" and u["pnl"] is None
    j = owner.get("/api/journal").json["summary"]
    assert j["wins"] == 1 and j["win_rate"] == 100.0 and j["win_rate_denominator"] == 1
    assert j["net_pnl"] is None and j["net_pnl_trades"] == 0  # unknown P&L is not counted as R0
    assert owner.post(f"/api/journal/{e['id']}", json={"notes": "x" * 501}).status_code == 400
    assert owner.post(f"/api/journal/{e['id']}", json={"emotion": "Greedy"}).status_code == 400
    assert owner.post(f"/api/journal/{e['id']}", json={"fill_entry": "-1"}).status_code == 400


def test_journal_summary_unknown_and_skipped(app):
    from balding.journal import summarize
    from balding.models import JournalEntry, now

    def J(**kw):
        return JournalEntry(signal_at=now(), updated_at=now(), **kw)
    rows = [J(decision="taken", state="closed", pnl_cents=5000, direction="LONG", market="EURUSD"),
            J(decision="taken", state="closed", pnl_cents=-2000, direction="LONG", market="EURUSD"),
            J(decision="taken", state="closed", direction="LONG", market="XAUUSD"),  # result unknown
            J(decision="skipped", direction="SHORT", market="XAUUSD"),
            J(decision="taken", state="open", direction="LONG", market="EURUSD")]
    s = summarize(rows)
    assert (s["wins"], s["losses"], s["skipped"], s["open"], s["unknown_result"]) == (1, 1, 1, 1, 1)
    assert s["win_rate"] == 50.0 and s["win_rate_denominator"] == 2  # skipped/unknown are not losses
    assert s["net_pnl"] == 30.0 and s["net_pnl_trades"] == 2


def test_journal_private_and_csv(app, owner):
    c, _ = user_with_credits(app, "fay", 3)
    s = signal_scan(c)
    eid = c.post("/api/journal", json={"scan_id": s["id"]}).json["entry"]["id"]
    c.post(f"/api/journal/{eid}", json={"decision": "taken", "notes": "=HYPERLINK(\"x\")"})
    # someone else (even the owner) cannot read, edit, log or export it
    assert owner.post(f"/api/journal/{eid}", json={"notes": "hi"}).status_code == 404
    assert owner.post("/api/journal", json={"scan_id": s["id"]}).status_code == 404
    assert owner.get("/api/journal").json["entries"] == []
    assert "HYPERLINK" not in owner.get("/api/journal/export.csv").get_data(as_text=True)
    r = c.get("/api/journal/export.csv")
    assert r.headers["Cache-Control"].startswith("no-store")
    assert "'=HYPERLINK" in r.get_data(as_text=True)
    # skipped clears fills
    e = c.post(f"/api/journal/{eid}", json={"decision": "skipped"}).json["entry"]
    assert e["result"] == "skipped" and e["fill_entry"] is None
    assert c.get("/api/journal?result=skipped").json["summary"]["skipped"] == 1


# ------------------------------------------------------------------ calculator

def test_position_size_maths():
    r = site.position_size("EURUSD", Decimal("1.0850"), Decimal("1.0830"), Decimal("1.0890"),
                           Decimal("10000"), Decimal("1"), Decimal("18.50"))
    # risk R100; stop 0.0020 USD/unit * 18.50 = R0.037/unit -> 2702 units -> 0.02 lot (rounded down)
    assert r["risk_zar"] == 100.0 and r["lots"] == 0.02 and r["units"] == 2000
    assert r["est_loss_zar"] == 74.0 and r["est_gain_zar"] == 148.0 and r["est_loss_zar"] <= r["risk_zar"]
    assert site.position_size("XAUUSD", 1, 2, 3, Decimal(1), Decimal(1), Decimal(1))["message"] == \
        "Position size unavailable for this instrument."
    assert site.position_size("EURUSD", Decimal(1), Decimal(1), Decimal(2), Decimal(1), Decimal(1), None)["available"] is False
    assert site.position_size("USDJPY", Decimal("150.00"), Decimal("149.50"), Decimal("151"), Decimal("10000"),
                              Decimal("1"), None)["needs_rate"]


def test_calc_endpoint(owner):
    s = signal_scan(owner)
    r = owner.post("/api/calc", json={"scan_id": s["id"], "balance": "10000", "risk_pct": "1", "rate": "18.5"}).json
    assert r["available"] and "Estimates only" in r["note"] and r["lots"] >= 0
    assert owner.post("/api/calc", json={"scan_id": s["id"]}).status_code == 400


# ------------------------------------------------------------------ public site + PWA

def test_site_settings_and_testimonials(app, owner):
    pub = Client(app)
    j = pub.get("/api/site").json
    assert j["tagline"] and j["testimonials"] == [] and "counters" not in j  # no counters unless owner enables
    c, _ = user_with_credits(app, "gus", 0)
    assert c.post("/api/admin/site", json={"tagline": "x"}).status_code in (403, 404)
    owner.post("/api/admin/site", json={"tagline": "Read the chart.", "show_counters": True})
    owner.post("/api/admin/testimonials", json={"text": "Clear levels.", "author": "T.M."})
    j = pub.get("/api/site").json
    assert j["tagline"] == "Read the chart." and j["counters"]["users"] == 2 and j["testimonials"] == []
    tid = owner.get("/api/admin/site").json["testimonials"][0]["id"]
    owner.post(f"/api/admin/testimonials/{tid}", json={"published": True})
    assert pub.get("/api/site").json["testimonials"] == [{"text": "Clear levels.", "author": "T.M."}]


def test_pwa_files_and_cache_policy(app):
    c = app.test_client()
    m = c.get("/manifest.webmanifest")
    assert m.status_code == 200 and json.loads(m.data)["display"] == "standalone"
    sizes = {i["sizes"] for i in json.loads(m.data)["icons"]}
    assert {"192x192", "512x512"} <= sizes
    sw = c.get("/sw.js").get_data(as_text=True)
    assert "/api/" in sw and "caches" in sw  # never caches the API
    for p in ("/static/icons/icon-192.png", "/static/icons/icon-512.png", "/static/icons/apple-touch-icon.png",
              "/favicon.ico"):
        assert c.get(p).status_code == 200, p
    assert c.get("/api/me").headers["Cache-Control"].startswith("no-store")
