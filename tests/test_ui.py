"""Emulated phone viewports (Chromium device emulation, not a physical phone)."""
import json
import shutil
import subprocess
import threading
from pathlib import Path

import pytest
from werkzeug.serving import make_server

from balding import synth
from balding.app import create_app
from conftest import PW, make_owner
from PIL import Image


@pytest.mark.skipif(not shutil.which("node"), reason="node + playwright needed")
def test_viewports_and_rotation_keep_highlight_on_candle(tmp_path):
    app = create_app(tmp_path / "data")
    make_owner(app)
    srv = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    chart = tmp_path / "long.png"
    synth.render(synth.scenario_long()).save(chart)
    out = tmp_path / "shots"
    out.mkdir()
    js = Path(__file__).with_name("ui_check.js")
    p = subprocess.run(["node", str(js), f"http://127.0.0.1:{srv.port}/", str(chart), str(out), "owner", PW],
                       capture_output=True, text=True, timeout=300, cwd="/tmp")
    srv.shutdown()
    assert p.returncode == 0, p.stderr
    res = json.loads(p.stdout.strip().splitlines()[-1])
    for r in res:
        assert r["highlightAligned"], r
        assert not r["horizontalScroll"], r
        assert not r["pageErrors"], r


@pytest.mark.skipif(not shutil.which("node"), reason="node + playwright needed")
def test_payment_flow_in_browser(tmp_path):
    app = create_app(tmp_path / "data")
    make_owner(app)
    srv = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    chart, proof = tmp_path / "long.png", tmp_path / "proof.png"
    synth.render(synth.scenario_long()).save(chart)
    Image.new("RGB", (300, 200), (230, 230, 230)).save(proof)  # synthetic proof
    out = tmp_path / "shots"
    out.mkdir()
    js = Path(__file__).with_name("payment_flow.js")
    p = subprocess.run(["node", str(js), f"http://127.0.0.1:{srv.port}", str(chart), str(proof), str(out), PW],
                       capture_output=True, text=True, timeout=300, cwd="/tmp")
    srv.shutdown()
    assert p.returncode == 0, p.stdout + p.stderr


@pytest.mark.skipif(not shutil.which("node"), reason="node + playwright needed")
def test_milestone_c_flow_in_browser(tmp_path):
    from balding import money
    from balding.auth import new_ref_code
    from balding.models import User, db
    from werkzeug.security import generate_password_hash
    app = create_app(tmp_path / "data")
    with app.app_context():
        u = User(email="trader@example.test", username="trader", password_hash=generate_password_hash(PW),
                 ref_code=new_ref_code())
        db.session.add(u)
        db.session.commit()
        money.change_credits(u.id, 7, "test", "seed:trader")
        db.session.commit()
    srv = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    charts = tmp_path / "charts"
    (charts / "batch").mkdir(parents=True)
    long_ = synth.scenario_long()
    synth.render(long_).save(charts / "primary.png")
    synth.render(synth.htf_of(long_, "up"), title="EURUSD · 1H · FX").save(charts / "htf.png")
    nt = synth.scenario_long(ob_low=1.0786)
    markets = [m for g in __import__("balding.pipeline").pipeline.MARKETS.values() for m, _ in g]
    for n, m in enumerate(markets):
        synth.render(long_ if m == "EURUSD" else nt, title=f"{m} · 15 · FX").save(charts / "batch" / f"{n:02d}_{m}.png")
    out = Path(__file__).resolve().parent.parent / "docs" / "evidence" / "c"
    out.mkdir(parents=True, exist_ok=True)
    js = Path(__file__).with_name("c_flow.js")
    p = subprocess.run(["node", str(js), f"http://127.0.0.1:{srv.port}", str(charts), str(out), PW],
                       capture_output=True, text=True, timeout=900, cwd="/tmp")
    srv.shutdown()
    assert p.returncode == 0, p.stdout + p.stderr


@pytest.mark.skipif(not shutil.which("node"), reason="node + playwright needed")
def test_milestone_d_flow_in_browser(tmp_path, monkeypatch):
    monkeypatch.setenv("BALDING_BACKTEST_MAX_BARS", "15")
    app = create_app(tmp_path / "data", demo=True)
    make_owner(app)
    srv = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    chart = tmp_path / "long.png"
    synth.render(synth.scenario_long()).save(chart)
    out = Path(__file__).resolve().parent.parent / "docs" / "evidence" / "d"
    out.mkdir(parents=True, exist_ok=True)
    js = Path(__file__).with_name("d_flow.js")
    p = subprocess.run(["node", str(js), f"http://127.0.0.1:{srv.port}", str(chart), str(out), PW],
                       capture_output=True, text=True, timeout=900, cwd="/tmp")
    srv.shutdown()
    assert p.returncode == 0, p.stdout + p.stderr
