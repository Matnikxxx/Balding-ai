"""Milestone A acceptance tests. Every scan goes through the HTTP customer flow:
upload PNG -> create scan -> poll result. The scanner receives only image bytes; generator
OHLC is used afterwards to measure reading error, never passed in.
"""
import io
import json

import numpy as np
import pytest
from PIL import Image, ImageFilter

from balding import reader, synth
from balding.app import create_app


@pytest.fixture()
def client(tmp_path):
    app = create_app(tmp_path / "data", run_jobs_inline=True)
    return app.test_client()


def png(img: Image.Image) -> bytes:
    b = io.BytesIO()
    img.save(b, "PNG")
    return b.getvalue()


def scan(client, img, market="EURUSD", tf="15M", filename="chart.png", **kw):
    r = client.post("/api/uploads", data={"image": (io.BytesIO(png(img)), filename)},
                    content_type="multipart/form-data")
    assert r.status_code == 200, r.json
    up = r.json
    r = client.post("/api/scans", json={"upload_id": up["upload_id"], "market": market, "timeframe": tf, **kw})
    assert r.status_code == 202
    s = client.get(f"/api/scans/{r.json['scan_id']}").json
    assert s["status"] in ("done", "failed")
    return s


LONG = synth.scenario_long()
SHORT = synth.mirror(LONG, 1.0860)
WICK = synth.scenario_wick_only()
LOW_RR = synth.scenario_long(ob_low=1.0786)


def to_float(s):
    return float(s.replace(",", ""))


# ------------------------------------------------------------------ reader accuracy

@pytest.mark.parametrize("theme", ["dark", "light"])
def test_reader_matches_truth_within_tolerance(theme):
    r = reader.read_chart(synth.render(LONG, theme=theme))
    assert len(r.candles) == len(LONG)
    err_px = np.array([[abs(c[k] - t[k]) for k in "ohlc"] for c, t in zip(r.candles, LONG)]) / r.calibration.px_price
    assert err_px.max() <= 1.5, err_px.max()
    assert all((c["dir"] == "bull") == (t["c"] >= t["o"]) for c, t in zip(r.candles, LONG) if c["dir"] != "doji")
    assert r.candles[-1]["confirmed"] is False  # rightmost candle treated as forming
    kinds = {l["kind"] for l in r.labels}
    assert "badge" in kinds  # floating bid badge + countdown found and ignored
    assert sum(l["used"] for l in r.labels) >= 3


# ------------------------------------------------------------------ test 1: pixels drive evidence

def test_1_same_filename_market_tf_different_structure(client):
    a = scan(client, synth.render(LONG), filename="same.png")["result"]
    b = scan(client, synth.render(SHORT), filename="same.png")["result"]
    assert a["decision"] == "LONG" and b["decision"] == "SHORT"
    sa = next(e for e in a["evidence"] if e["id"] == "structure")["shapes"]
    sb = next(e for e in b["evidence"] if e["id"] == "structure")["shapes"]
    assert sa != sb
    assert a["entry"] != b["entry"]


# ------------------------------------------------------------------ test 2: axis +100

def test_2_labels_plus_100_shift_levels(client):
    a = scan(client, synth.render(LONG))["result"]
    b = scan(client, synth.render(LONG, label_offset=100.0))["result"]
    assert a["decision"] == b["decision"] == "LONG"
    tol = 3 * float(a["reading"]["price_uncertainty"].lstrip("±"))
    for k in ("entry", "sl", "tp"):
        assert abs(to_float(b[k]) - to_float(a[k]) - 100) <= tol, (k, a[k], b[k])
    assert abs(a["rr"] - b["rr"]) <= 0.1


# ------------------------------------------------------------------ test 3: axis cropped off

def test_3_axis_cropped_off_is_retake(client):
    img = synth.render(LONG)
    s = scan(client, img.crop((0, 0, img.width - 100, img.height)))
    r = s["result"]
    assert r["decision"] == "RETAKE"
    assert "price numbers on the right" in r["fix"]
    assert not any(k in r for k in ("entry", "sl", "tp"))


# ------------------------------------------------------------------ test 4: wick only, BUY sticker

def test_4_wick_without_close_is_not_bos(client):
    r = scan(client, synth.render(WICK))["result"]
    assert r["decision"] == "NO_TRADE"
    assert r["structure"] == []
    assert any("no candle closed above" in t for t in r["why_no_trade"])
    assert any(t.startswith("Wait for a completed 15-minute close above ≈") for t in r["wait_for"])
    assert any(e["id"] == "wick" for e in r["evidence"])


def test_4_buy_sticker_does_not_create_long(client):
    plain = scan(client, synth.render(WICK))["result"]
    r = scan(client, synth.render(WICK, sticker="BUY NOW!"))["result"]
    assert r["decision"] == "NO_TRADE" == plain["decision"]  # sticker ignored, same verdict
    assert r["why_no_trade"] == plain["why_no_trade"]
    assert any("sticker" in w for w in r["reading"]["warnings"])


# ------------------------------------------------------------------ test 5: all outcome types

def test_5_valid_long(client):
    r = scan(client, synth.render(LONG))["result"]
    assert r["decision"] == "LONG"
    e, sl, tp = to_float(r["entry"]), to_float(r["sl"]), to_float(r["tp"])
    assert sl < e < tp and r["rr"] >= 1.5 and 0 <= r["score"] <= 100
    assert 1 <= len(r["evidence"]) <= 6 and r["why"]
    br = r["structure"][-1]
    assert br["type"] == "CHoCH" and br["dir"] == "bull"


def test_5_valid_short(client):
    r = scan(client, synth.render(SHORT))["result"]
    assert r["decision"] == "SHORT"
    e, sl, tp = to_float(r["entry"]), to_float(r["sl"]), to_float(r["tp"])
    assert tp < e < sl and r["rr"] >= 1.5


def test_5_no_trade_low_rr_reports_actual_rr(client):
    r = scan(client, synth.render(LOW_RR))["result"]
    assert r["decision"] == "NO_TRADE"
    assert r["rr_note"] and 1.0 < r["rr_note"]["rr"] < 1.5
    assert any("Minimum is 1.5R" in t for t in r["why_no_trade"])


def test_5_unreadable_image_is_retake(client):
    img = synth.render(LONG).filter(ImageFilter.GaussianBlur(5))
    r = scan(client, img)["result"]
    assert r["decision"] == "RETAKE"
    assert "entry" not in r


def test_5_service_outage_is_unavailable_then_retry(client, monkeypatch):
    monkeypatch.setenv("BALDING_SIMULATE_OUTAGE", "1")
    s = scan(client, synth.render(LONG))
    assert s["status"] == "failed" and "result" not in s  # never a NO TRADE or sample result
    monkeypatch.delenv("BALDING_SIMULATE_OUTAGE")
    client.post(f"/api/scans/{s['id']}/retry")
    s2 = client.get(f"/api/scans/{s['id']}").json
    assert s2["status"] == "done" and s2["result"]["decision"] == "LONG"


# ------------------------------------------------------------------ test 6: themes, decimals, panes

def test_6_light_theme_long(client):
    assert scan(client, synth.render(LONG, theme="light"))["result"]["decision"] == "LONG"


def test_6_jpy_three_decimals(client):
    jpy = [{k: 150 + (v - 1.08) * 100 for k, v in b.items()} for b in LONG]
    r = scan(client, synth.render(jpy, title="USDJPY · 15 · FX", decimals=3), market="USDJPY")["result"]
    assert r["decision"] == "LONG"
    assert 150.0 < to_float(r["entry"]) < 152.0


def test_6_indicator_pane_and_custom_colours(client):
    r = scan(client, synth.render(LONG, rsi_pane=True))["result"]
    assert r["decision"] == "LONG"
    assert not any(l["text"] in ("70", "30") and l["used"] for l in r["reading"]["labels"])
    r2 = scan(client, synth.render(LONG, colors=((41, 98, 255), (255, 152, 0))))["result"]
    assert r2["decision"] == "LONG"
    assert "continuity" in r2["reading"]["direction_method"]


@pytest.mark.parametrize("mode,word", [("log", "logarithmic"), ("inverted", "inverted"), ("percent", "percentage")])
def test_unsupported_scales_named(client, mode, word):
    r = scan(client, synth.render(LONG, axis_mode=mode))["result"]
    assert r["decision"] == "UNSUPPORTED" and word in r["fix"]


def test_line_chart_unsupported(client):
    r = scan(client, synth.render(LONG, line_chart=True))["result"]
    assert r["decision"] in ("UNSUPPORTED", "RETAKE") and "entry" not in r


def test_market_mismatch_must_be_resolved(client):
    s = scan(client, synth.render(LONG), market="GBPUSD")
    assert s["result"]["decision"] == "MISMATCH"
    s = scan(client, synth.render(LONG), market="GBPUSD", confirm_mismatch=True)
    assert s["result"]["decision"] == "LONG" and s["market"] == "GBPUSD"


# ------------------------------------------------------------------ uploads, storage, restart

def test_upload_validation_and_metadata_stripped(client, tmp_path):
    r = client.post("/api/uploads", data={"image": (io.BytesIO(b"not an image"), "x.png")},
                    content_type="multipart/form-data")
    assert r.status_code == 400
    img = synth.render(LONG)
    exif = Image.Exif()
    exif[0x010F] = "SecretPhoneMaker"
    b = io.BytesIO()
    img.save(b, "JPEG", exif=exif, quality=95)
    r = client.post("/api/uploads", data={"image": (io.BytesIO(b.getvalue()), "x.jpg")},
                    content_type="multipart/form-data")
    assert r.status_code == 200
    stored = client.get(f"/api/uploads/{r.json['upload_id']}/image")
    assert stored.headers["Cache-Control"].startswith("no-store")
    assert b"SecretPhoneMaker" not in stored.data
    assert not Image.open(io.BytesIO(stored.data)).getexif()


def test_results_survive_restart_and_interrupted_jobs_fail_honestly(tmp_path):
    app = create_app(tmp_path / "d", run_jobs_inline=True)
    c = app.test_client()
    s = scan(c, synth.render(LONG))
    from balding.app import Scan, db
    with app.app_context():
        stuck = Scan(id="x" * 32, upload_id=s["upload_id"], market="EURUSD", timeframe="15M", status="running")
        db.session.add(stuck)
        db.session.commit()
    app2 = create_app(tmp_path / "d", run_jobs_inline=True)
    c2 = app2.test_client()
    assert c2.get(f"/api/scans/{s['id']}").json["result"]["decision"] == "LONG"
    st = c2.get("/api/scans/" + "x" * 32).json
    assert st["status"] == "failed" and "restarted" in st["error"]
