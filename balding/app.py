"""Balding AI web app (milestone A: scanner). Run: python -m balding.app"""
from __future__ import annotations

import hashlib
import io
import json
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from flask import Flask, abort, jsonify, request, send_file, send_from_directory
from flask_sqlalchemy import SQLAlchemy
from PIL import Image, ImageOps

from . import pipeline

ROOT = Path(__file__).resolve().parent.parent
MAX_BYTES = 10 * 1024 * 1024
db = SQLAlchemy()


def now():
    return datetime.now(timezone.utc)


class Upload(db.Model):
    id = db.Column(db.String(32), primary_key=True)
    created_at = db.Column(db.DateTime(timezone=True), default=now, nullable=False)
    sha256 = db.Column(db.String(64), nullable=False)
    width = db.Column(db.Integer, nullable=False)
    height = db.Column(db.Integer, nullable=False)
    detected_market = db.Column(db.String(16))
    detected_timeframe = db.Column(db.String(8))


class Scan(db.Model):
    id = db.Column(db.String(32), primary_key=True)
    upload_id = db.Column(db.String(32), db.ForeignKey("upload.id"), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), default=now, nullable=False)
    finished_at = db.Column(db.DateTime(timezone=True))
    market = db.Column(db.String(16), nullable=False)
    timeframe = db.Column(db.String(8), nullable=False)
    confirmed_mismatch = db.Column(db.Boolean, default=False, nullable=False)
    status = db.Column(db.String(16), default="queued", nullable=False)  # queued|running|done|failed
    stage = db.Column(db.String(64))
    decision = db.Column(db.String(16))
    result_json = db.Column(db.Text)
    error = db.Column(db.String(200))


def create_app(data_dir: str | os.PathLike | None = None, run_jobs_inline: bool = False) -> Flask:
    data = Path(data_dir or os.environ.get("BALDING_DATA", ROOT / "data"))
    (data / "uploads").mkdir(parents=True, exist_ok=True)
    app = Flask(__name__, static_folder=None)
    app.config.update(SQLALCHEMY_DATABASE_URI=f"sqlite:///{data / 'balding.db'}", MAX_CONTENT_LENGTH=MAX_BYTES + 65536)
    app.config["DATA"] = data
    app.json.sort_keys = False  # keep market categories in catalogue order
    app.config["INLINE"] = run_jobs_inline
    db.init_app(app)
    jobs = threading.Semaphore(2)

    with app.app_context():
        db.create_all()
        # a job that was running when the server stopped did not finish: report it honestly
        for s in Scan.query.filter(Scan.status.in_(["queued", "running"])).all():
            s.status, s.error = "failed", "The server restarted before this analysis finished."
        db.session.commit()

    def upload_path(uid):
        return data / "uploads" / f"{uid}.png"

    @app.after_request
    def headers(resp):
        if request.path.startswith("/api/"):
            resp.headers["Cache-Control"] = "no-store, private"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "same-origin"
        return resp

    @app.get("/")
    def index():
        return send_from_directory(ROOT / "static", "index.html")

    @app.get("/static/<path:name>")
    def static_files(name):
        return send_from_directory(ROOT / "static", name)

    @app.get("/api/markets")
    def markets():
        return jsonify(markets=pipeline.MARKETS, timeframes=pipeline.TIMEFRAMES)

    @app.post("/api/uploads")
    def create_upload():
        f = request.files.get("image")
        if not f:
            return jsonify(error="No image attached."), 400
        raw = f.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            return jsonify(error="Image is larger than 10 MB."), 413
        try:
            img = Image.open(io.BytesIO(raw))
            fmt = img.format
            img.verify()
            img = Image.open(io.BytesIO(raw))
        except Exception:
            return jsonify(error="That file is not a readable PNG or JPEG image."), 400
        if fmt not in ("PNG", "JPEG"):
            return jsonify(error="Upload a PNG or JPEG screenshot."), 400
        img = ImageOps.exif_transpose(img).convert("RGB")
        w, h = img.size
        if w < 300 or h < 200 or w > 8000 or h > 8000:
            return jsonify(error="Image size must be between 300×200 and 8000×8000 pixels."), 400
        uid = uuid.uuid4().hex
        clean = Image.new("RGB", img.size)  # re-encode pixels only: drops EXIF/GPS metadata
        clean.paste(img)
        clean.save(upload_path(uid), "PNG")
        info = pipeline.inspect(upload_path(uid))
        db.session.add(Upload(id=uid, sha256=hashlib.sha256(raw).hexdigest(), width=w, height=h,
                              detected_market=info["detected_market"], detected_timeframe=info["detected_timeframe"]))
        db.session.commit()
        return jsonify(upload_id=uid, **info)

    @app.get("/api/uploads/<uid>/image")
    def upload_image(uid):
        if not db.session.get(Upload, uid) or not upload_path(uid).exists():
            abort(404)
        return send_file(upload_path(uid), mimetype="image/png", max_age=0)

    def run_job(app, scan_id):
        with app.app_context():
            s = db.session.get(Scan, scan_id)

            def progress(stage):
                s.stage = stage
                db.session.commit()

            with jobs:
                s.status = "running"
                progress("Reading price scale")
                try:
                    if os.environ.get("BALDING_SIMULATE_OUTAGE") == "1":
                        raise RuntimeError("simulated outage")
                    res = pipeline.run(upload_path(s.upload_id), s.market, s.timeframe, progress, s.confirmed_mismatch)
                    s.result_json, s.decision, s.status = json.dumps(res), res["decision"], "done"
                except Exception as e:  # never disguise a failure as NO TRADE
                    app.logger.error("scan %s failed: %s", scan_id, type(e).__name__)
                    s.status, s.error = "failed", "The analysis did not finish."
                s.finished_at = now()
                s.stage = None
                db.session.commit()

    def start(scan):
        if app.config["INLINE"]:
            run_job(app, scan.id)
        else:
            threading.Thread(target=run_job, args=(app, scan.id), daemon=True).start()

    @app.post("/api/scans")
    def create_scan():
        body = request.get_json(silent=True) or {}
        up = db.session.get(Upload, str(body.get("upload_id", "")))
        if not up:
            return jsonify(error="Upload not found. Please upload the screenshot again."), 404
        market, tf = body.get("market"), body.get("timeframe")
        if market not in pipeline.MARKET_NAMES or tf not in pipeline.TIMEFRAMES:
            return jsonify(error="Choose a supported market and timeframe."), 400
        s = Scan(id=uuid.uuid4().hex, upload_id=up.id, market=market, timeframe=tf,
                 confirmed_mismatch=bool(body.get("confirm_mismatch")))
        db.session.add(s)
        db.session.commit()
        start(s)
        return jsonify(scan_id=s.id), 202

    @app.post("/api/scans/<sid>/retry")
    def retry(sid):
        s = db.session.get(Scan, sid) or abort(404)
        if s.status != "failed":
            return jsonify(scan_id=s.id)  # completed results are reopened, not re-run
        s.status, s.error, s.result_json = "queued", None, None
        db.session.commit()
        start(s)
        return jsonify(scan_id=s.id), 202

    @app.get("/api/scans/<sid>")
    def get_scan(sid):
        s = db.session.get(Scan, sid) or abort(404)
        out = {"id": s.id, "status": s.status, "stage": s.stage, "market": s.market, "timeframe": s.timeframe,
               "upload_id": s.upload_id, "uploaded_at": s.created_at.isoformat() if s.created_at else None,
               "error": s.error}
        if s.result_json:
            out["result"] = json.loads(s.result_json)
        return jsonify(out)

    return app


if __name__ == "__main__":
    create_app().run(host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))
