"""Balding AI web app. Run: python -m balding.app"""
from __future__ import annotations

import hashlib
import io
import json
import os
import secrets
import threading
import uuid
from datetime import timedelta
from pathlib import Path

from flask import Flask, abort, g, jsonify, request, send_file, send_from_directory
from PIL import Image, ImageOps

from . import auth, money, pipeline
from .models import (CreditEntry, Notification, Order, Proof, ReferralReward, Scan, Upload, User, aware, db, now)

ROOT = Path(__file__).resolve().parent.parent
MAX_BYTES = 10 * 1024 * 1024
MAX_PROOF_BYTES = 3 * 1024 * 1024
SUBMITTED_MSG = "Payment submitted. We aim to review it within 24 hours."
# Fictional transfer details for the demo. Real details are configured on the server at deployment,
# never typed into chat or committed.
BANK = {
    "bank": os.environ.get("BALDING_BANK_NAME", "DEMO BANK (fictional — do not pay)"),
    "account_name": os.environ.get("BALDING_BANK_ACCOUNT_NAME", "Balding AI DEMO"),
    "account_number": os.environ.get("BALDING_BANK_ACCOUNT_NUMBER", "000 000 0000 (fictional)"),
    "branch_code": os.environ.get("BALDING_BANK_BRANCH", "000000"),
    "demo": not os.environ.get("BALDING_BANK_ACCOUNT_NUMBER"),
}


def _secret_key(data: Path) -> str:
    if os.environ.get("BALDING_SECRET_KEY"):
        return os.environ["BALDING_SECRET_KEY"]
    f = data / "secret_key"
    if not f.exists():
        f.write_text(secrets.token_hex(32))
        f.chmod(0o600)
    return f.read_text().strip()


def clean_image(raw: bytes, max_bytes: int, min_size=(300, 200)):
    """Validate actual image content, apply EXIF orientation, return a metadata-free RGB image."""
    if len(raw) > max_bytes:
        raise ValueError(f"Image is larger than {max_bytes // (1024 * 1024)} MB.")
    try:
        img = Image.open(io.BytesIO(raw))
        fmt = img.format
        img.verify()
        img = Image.open(io.BytesIO(raw))
    except Exception:
        raise ValueError("That file is not a readable PNG or JPEG image.")
    if fmt not in ("PNG", "JPEG"):
        raise ValueError("Upload a PNG or JPEG image.")
    img = ImageOps.exif_transpose(img).convert("RGB")
    w, h = img.size
    if w < min_size[0] or h < min_size[1] or w > 8000 or h > 8000:
        raise ValueError(f"Image size must be between {min_size[0]}×{min_size[1]} and 8000×8000 pixels.")
    out = Image.new("RGB", img.size)  # pixels only: EXIF/GPS dropped
    out.paste(img)
    return out


def create_app(data_dir: str | os.PathLike | None = None, run_jobs_inline: bool = False, demo: bool | None = None) -> Flask:
    data = Path(data_dir or os.environ.get("BALDING_DATA", ROOT / "data"))
    for sub in ("uploads", "proofs"):
        (data / sub).mkdir(parents=True, exist_ok=True)
    app = Flask(__name__, static_folder=None)
    app.config.update(
        SQLALCHEMY_DATABASE_URI=f"sqlite:///{data / 'balding.db'}", MAX_CONTENT_LENGTH=MAX_BYTES + 65536,
        SECRET_KEY=_secret_key(data), SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("BALDING_SECURE_COOKIES") == "1",
        PERMANENT_SESSION_LIFETIME=timedelta(days=14),
        DEMO_RESET_LINKS=(os.environ.get("BALDING_DEMO") == "1") if demo is None else demo,
        DATA=data, INLINE=run_jobs_inline)
    app.json.sort_keys = False  # keep catalogue and market order
    db.init_app(app)
    app.register_blueprint(auth.bp)
    from .admin import bp as admin_bp
    app.register_blueprint(admin_bp)
    jobs = threading.Semaphore(2)

    with app.app_context():
        db.create_all()
        for s in Scan.query.filter(Scan.status.in_(["queued", "running"])).all():
            s.status, s.error = "failed", "The server restarted before this analysis finished."
        db.session.commit()

    def upload_path(uid):
        return data / "uploads" / f"{uid}.png"

    app.config["UPLOAD_PATH"] = upload_path

    @app.before_request
    def before():
        auth.load_user()
        auth.check_csrf()

    @app.after_request
    def headers(resp):
        if request.path.startswith("/api/"):
            resp.headers["Cache-Control"] = "no-store, private"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "same-origin"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Content-Security-Policy"] = ("default-src 'self'; img-src 'self' blob: data:; style-src 'self'; "
                                                   "script-src 'self'; frame-ancestors 'none'")
        return resp

    @app.teardown_request
    def rollback_on_error(exc):
        if exc:
            db.session.rollback()

    @app.get("/")
    def index():
        return send_from_directory(ROOT / "static", "index.html")

    @app.get("/static/<path:name>")
    def static_files(name):
        return send_from_directory(ROOT / "static", name)

    # ------------------------------------------------------------ catalogue
    @app.get("/api/markets")
    def markets():
        return jsonify(markets=pipeline.MARKETS, timeframes=pipeline.TIMEFRAMES)

    @app.get("/api/packages")
    def packages():
        return jsonify(packages=money.catalogue(), version=money.CATALOGUE_VERSION)

    # ------------------------------------------------------------ uploads + scans
    def own_or_owner(obj_user_id):
        if not g.user or (obj_user_id != g.user.id and not g.user.is_owner):
            abort(404)  # 404, not 403: do not reveal that someone else's record exists

    @app.post("/api/uploads")
    @auth.login_required
    def create_upload():
        auth.rate_limit("upload")
        f = request.files.get("image")
        if not f:
            return jsonify(error="No image attached."), 400
        try:
            img = clean_image(f.read(MAX_BYTES + 1), MAX_BYTES)
        except ValueError as e:
            return jsonify(error=str(e)), 400
        uid = uuid.uuid4().hex
        img.save(upload_path(uid), "PNG")
        info = pipeline.inspect(upload_path(uid))
        db.session.add(Upload(id=uid, user_id=g.user.id, sha256=hashlib.sha256(img.tobytes()).hexdigest(),
                              width=img.width, height=img.height, detected_market=info["detected_market"],
                              detected_timeframe=info["detected_timeframe"]))
        db.session.commit()
        return jsonify(upload_id=uid, **info)

    @app.get("/api/uploads/<uid>/image")
    @auth.login_required
    def upload_image(uid):
        up = db.session.get(Upload, uid) or abort(404)
        own_or_owner(up.user_id)
        if not upload_path(uid).exists():
            abort(404)
        r = send_file(upload_path(uid), mimetype="image/png", max_age=0)
        r.headers["Cache-Control"] = "no-store, private"
        return r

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
                    u = db.session.get(User, s.user_id)
                    # charge exactly 1, only for a saved LONG/SHORT, in the same commit as the result
                    if res["decision"] in ("LONG", "SHORT") and s.billed and not u.scans_free():
                        try:
                            money.change_credits(u.id, -1, "scan", f"scan:{s.id}", note=f"{s.market} {s.timeframe}")
                            s.credits_used = 1
                        except money.Refused:
                            s.credits_used = 0  # balance was changed by the owner while the scan ran
                except Exception as e:  # never disguise a failure as NO TRADE
                    db.session.rollback()
                    s = db.session.get(Scan, scan_id)
                    app.logger.error("scan %s failed: %s", scan_id, type(e).__name__)
                    s.status, s.error, s.result_json = "failed", "The analysis did not finish.", None
                s.finished_at, s.stage = now(), None
                db.session.commit()

    def start(scan_id: str):
        """Call only after commit. Takes the id, not the object: touching an expired object would
        reopen a write transaction and block the job's own connection."""
        db.session.close()
        if app.config["INLINE"]:
            run_job(app, scan_id)
        else:
            threading.Thread(target=run_job, args=(app, scan_id), daemon=True).start()

    def held_credits(user_id):
        return Scan.query.filter(Scan.user_id == user_id, Scan.billed.is_(True),
                                 Scan.status.in_(["queued", "running"])).count()

    @app.post("/api/scans")
    @auth.login_required
    def create_scan():
        body = request.get_json(silent=True) or {}
        up = db.session.get(Upload, str(body.get("upload_id", "")))
        if not up or up.user_id != g.user.id:
            return jsonify(error="Upload not found. Please upload the screenshot again."), 404
        market, tf = body.get("market"), body.get("timeframe")
        if market not in pipeline.MARKET_NAMES or tf not in pipeline.TIMEFRAMES:
            return jsonify(error="Choose a supported market and timeframe."), 400
        billed = not g.user.scans_free()
        if billed and g.user.credits - held_credits(g.user.id) < 1:
            return jsonify(error="Buy credits to scan.", need_credits=True), 402
        s = Scan(id=uuid.uuid4().hex, user_id=g.user.id, upload_id=up.id, market=market, timeframe=tf,
                 confirmed_mismatch=bool(body.get("confirm_mismatch")), billed=billed)
        db.session.add(s)
        sid = s.id
        db.session.commit()
        start(sid)
        return jsonify(scan_id=sid), 202

    @app.post("/api/scans/<sid>/retry")
    @auth.login_required
    def retry(sid):
        s = db.session.get(Scan, sid) or abort(404)
        own_or_owner(s.user_id)
        if s.status != "failed":
            return jsonify(scan_id=s.id)  # completed results are reopened free, never re-run or re-billed
        u = db.session.get(User, s.user_id)
        s.billed = not u.scans_free()
        if s.billed and u.credits - held_credits(u.id) < 1:
            return jsonify(error="Buy credits to scan.", need_credits=True), 402
        s.status, s.error, s.result_json = "queued", None, None
        db.session.commit()
        start(sid)
        return jsonify(scan_id=sid), 202

    def scan_json(s):
        out = {"id": s.id, "status": s.status, "stage": s.stage, "market": s.market, "timeframe": s.timeframe,
               "upload_id": s.upload_id, "uploaded_at": aware(s.created_at).isoformat(), "error": s.error,
               "credits_used": s.credits_used, "billed": s.billed}
        if s.result_json:
            out["result"] = json.loads(s.result_json)
        return out

    @app.get("/api/scans/<sid>")
    @auth.login_required
    def get_scan(sid):
        s = db.session.get(Scan, sid) or abort(404)
        own_or_owner(s.user_id)
        return jsonify(scan_json(s))

    @app.get("/api/history")
    @auth.login_required
    def history():
        rows = (Scan.query.filter(Scan.user_id == g.user.id, Scan.decision.in_(["LONG", "SHORT"]),
                                  Scan.archived.is_(False)).order_by(Scan.created_at.desc()).limit(20).all())
        out = []
        for s in rows:
            r = json.loads(s.result_json)
            out.append({"id": s.id, "market": s.market, "timeframe": s.timeframe, "direction": s.decision,
                        "entry": r["entry"], "sl": r["sl"], "tp": r["tp"], "rr": r["rr"], "score": r["score"],
                        "at": aware(s.created_at).isoformat(), "outcome": "UNVERIFIED", "credits_used": s.credits_used})
        return jsonify(history=out)

    # ------------------------------------------------------------ orders + proofs
    def order_json(o):
        snap = json.loads(o.package_snapshot)
        return {"id": o.id, "reference": o.reference, "package": snap, "amount": money.rand(o.amount_cents),
                "amount_cents": o.amount_cents, "credits": o.credits, "days": o.days, "status": o.status,
                "has_proof": bool(o.proof_id), "proof_id": o.proof_id,
                "created_at": aware(o.created_at).isoformat(),
                "submitted_at": aware(o.submitted_at).isoformat() if o.submitted_at else None,
                "reviewed_at": aware(o.reviewed_at).isoformat() if o.reviewed_at else None,
                "review_note": o.review_note}

    app.config["ORDER_JSON"] = order_json

    @app.post("/api/orders")
    @auth.login_required
    def create_order():
        auth.rate_limit("order")
        b = request.get_json(silent=True) or {}
        try:
            o = money.create_order(g.user, str(b.get("package", "")))  # price/credits come from the catalogue only
        except money.Refused as e:
            return jsonify(error=str(e)), 400
        db.session.commit()
        return jsonify(order=order_json(o), bank=BANK), 201

    @app.get("/api/orders")
    @auth.login_required
    def my_orders():
        rows = Order.query.filter_by(user_id=g.user.id).order_by(Order.created_at.desc()).all()
        return jsonify(orders=[order_json(o) for o in rows], bank=BANK)

    @app.get("/api/orders/<int:oid>")
    @auth.login_required
    def get_order(oid):
        o = db.session.get(Order, oid) or abort(404)
        own_or_owner(o.user_id)
        return jsonify(order=order_json(o), bank=BANK)

    @app.post("/api/orders/<int:oid>/submit")
    @auth.login_required
    def submit_order(oid):
        auth.rate_limit("proof")
        o = db.session.get(Order, oid) or abort(404)
        if o.user_id != g.user.id:
            abort(404)
        if o.status != "AWAITING_PAYMENT":
            return jsonify(error="This order was already submitted."), 409
        if str(request.form.get("reference", "")).strip().upper() != o.reference:
            return jsonify(error=f"Enter the transfer reference exactly as shown ({o.reference})."), 400
        f = request.files.get("proof")
        if f:
            try:
                img = clean_image(f.read(MAX_PROOF_BYTES + 1), MAX_PROOF_BYTES, min_size=(50, 50))
            except ValueError as e:
                return jsonify(error=str(e)), 400
            pid = uuid.uuid4().hex
            img.save(data / "proofs" / f"{pid}.png", "PNG")
            db.session.add(Proof(id=pid, user_id=g.user.id))
            o.proof_id = pid
        o.status, o.submitted_at = "PENDING", now()
        money.notify(g.user.id, f"{SUBMITTED_MSG} Reference {o.reference}.")
        db.session.commit()
        return jsonify(order=order_json(o), message=SUBMITTED_MSG)

    @app.get("/api/proofs/<pid>")
    @auth.login_required
    def proof(pid):
        p = db.session.get(Proof, pid) or abort(404)
        own_or_owner(p.user_id)
        r = send_file(data / "proofs" / f"{pid}.png", mimetype="image/png", max_age=0)
        r.headers["Cache-Control"] = "no-store, private"
        return r

    # ------------------------------------------------------------ wallet, notifications, referrals
    @app.get("/api/wallet")
    @auth.login_required
    def wallet():
        rows = CreditEntry.query.filter_by(user_id=g.user.id).order_by(CreditEntry.id.desc()).limit(50).all()
        return jsonify(user=auth.public_user(g.user), held=held_credits(g.user.id),
                       ledger=[{"delta": r.delta, "balance": r.balance_after, "kind": r.kind, "note": r.note,
                                "at": aware(r.created_at).isoformat()} for r in rows])

    @app.get("/api/notifications")
    @auth.login_required
    def notifications():
        rows = Notification.query.filter_by(user_id=g.user.id).order_by(Notification.id.desc()).limit(30).all()
        return jsonify(notifications=[{"id": n.id, "text": n.text, "read": n.read, "at": aware(n.created_at).isoformat()}
                                      for n in rows], unread=sum(not n.read for n in rows))

    @app.post("/api/notifications/read")
    @auth.login_required
    def notifications_read():
        Notification.query.filter_by(user_id=g.user.id, read=False).update({"read": True})
        db.session.commit()
        return jsonify(ok=True)

    @app.get("/api/referrals")
    @auth.login_required
    def referrals():
        signups = User.query.filter_by(referred_by_id=g.user.id).count()
        rewards = ReferralReward.query.filter_by(referrer_id=g.user.id).order_by(ReferralReward.id.desc()).all()
        return jsonify(code=g.user.ref_code, path=f"/?ref={g.user.ref_code}", signups=signups,
                       successful=len(rewards), credits_earned=sum(r.credits for r in rewards),
                       rewards=[{"username": db.session.get(User, r.referred_user_id).username, "credits": r.credits,
                                 "at": aware(r.created_at).isoformat()} for r in rewards])

    return app


if __name__ == "__main__":
    create_app().run(host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))
