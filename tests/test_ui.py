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
