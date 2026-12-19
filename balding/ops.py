"""Owner operations: pause switch, daily usage limit, processing-cost monitor, readiness screen, tracker trigger.
Operator costs are separate from customer credits: a free NO TRADE still uses the server's CPU."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import datetime, timedelta, timezone

from flask import Blueprint, current_app, g, jsonify, request

from . import auth, marketdata, pipeline, tracking
from .models import Backtest, Batch, Order, Scan, SiteSetting, User, db

bp = Blueprint("ops", __name__)
owner = auth.owner_required()
owner_fresh = auth.owner_required(fresh=True)


def setting(key, default=None):
    row = db.session.get(SiteSetting, key)
    return row.value if row else default


def put(key, value):
    row = db.session.get(SiteSetting, key) or SiteSetting(key=key)
    row.value = str(value)[:300]
    db.session.add(row)


def analyses_since(t):
    t = t.replace(tzinfo=None)
    scans = Scan.query.filter(Scan.created_at >= t).count()
    bars = db.session.query(db.func.coalesce(db.func.sum(Backtest.total), 0)).filter(Backtest.created_at >= t).scalar()
    return scans + int(bars)


def gate(user, units: int):
    """None if this new analysis may start, else the message to show. Nothing is charged when refused."""
    if user.is_owner:
        return None  # the owner can always test, even while customers are paused
    if setting("paused") == "1":
        return "Scanning is paused by the owner for a short while. No credits were used."
    limit = int(setting("daily_limit", "0") or 0)
    if limit:
        day = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
        if analyses_since(day) + units > limit:
            return "Today's processing limit has been reached. Please try again tomorrow. No credits were used."
    return None


def usage(since):
    t = since.replace(tzinfo=None)
    scans = Scan.query.filter(Scan.created_at >= t)
    cpu = (db.session.query(db.func.coalesce(db.func.sum(Scan.cpu_ms), 0)).filter(Scan.created_at >= t).scalar()
           + db.session.query(db.func.coalesce(db.func.sum(Backtest.cpu_ms), 0)).filter(Backtest.created_at >= t).scalar())
    rate = int(setting("cpu_hour_cents", "0") or 0)
    return {"scans": scans.filter(Scan.batch_id.is_(None)).count(), "batch_items": scans.filter(Scan.batch_id.isnot(None)).count(),
            "no_trade_or_retake": scans.filter(Scan.decision.notin_(["LONG", "SHORT"])).count(),
            "failed": scans.filter(Scan.status == "failed").count(),
            "backtests": Backtest.query.filter(Backtest.created_at >= t).count(),
            "backtest_bars": int(db.session.query(db.func.coalesce(db.func.sum(Backtest.total), 0)).filter(Backtest.created_at >= t).scalar()),
            "cpu_seconds": round(cpu / 1000, 1), "est_cost_cents": round(cpu / 3_600_000 * rate)}


@bp.get("/api/accuracy")
def accuracy():
    """Public forward statistics: real (non-demo) canonical signals only; backtests and journals never count."""
    return jsonify(tracking.public_accuracy())


@bp.get("/api/accuracy/me")
@auth.login_required
def my_accuracy():
    return jsonify(tracking.personal_accuracy(g.user.id))


@bp.get("/api/admin/ops")
@owner
def ops():
    nowu = datetime.now(timezone.utc)
    day = nowu.replace(hour=0, minute=0, second=0, microsecond=0)
    src = marketdata.get_source(current_app)
    top = (db.session.query(User.username, db.func.count(Backtest.id)).join(Backtest, Backtest.user_id == User.id)
           .group_by(User.username).order_by(db.func.count(Backtest.id).desc()).limit(5).all())
    return jsonify(
        paused=setting("paused") == "1", daily_limit=int(setting("daily_limit", "0") or 0),
        cpu_hour_cents=int(setting("cpu_hour_cents", "0") or 0),
        today=usage(day), week=usage(nowu - timedelta(days=7)), analyses_today=analyses_since(day),
        metered_providers="None connected. Image reading runs on this server (Tesseract); no paid API is called.",
        jobs={"scans_waiting": Scan.query.filter(Scan.status.in_(["queued", "running"])).count(),
              "batches_running": Batch.query.filter_by(status="running").count(),
              "backtests_running": Backtest.query.filter_by(status="running").count()},
        failures={"batches_failed_7d": Batch.query.filter(Batch.status == "failed", Batch.created_at >= (nowu - timedelta(days=7)).replace(tzinfo=None)).count(),
                  "backtests_failed_7d": Backtest.query.filter(Backtest.status == "failed", Backtest.created_at >= (nowu - timedelta(days=7)).replace(tzinfo=None)).count()},
        tracker={"last_ok": setting("tracker_last_ok"), "last_run": setting("tracker_last_run"),
                 "last_result": json.loads(setting("tracker_last_result", "null") or "null"),
                 "hourly": os.environ.get("BALDING_TRACKER_HOURLY") == "1"},
        data_source=src.label if src else None,
        backtest_usage={"total": Backtest.query.count(), "top_users": [{"username": u, "count": n} for u, n in top]},
        performance=tracking.public_accuracy())


@bp.post("/api/admin/ops")
@owner_fresh
def ops_update():
    b = request.get_json(silent=True) or {}
    if "paused" in b:
        put("paused", "1" if b["paused"] else "0")
    for k in ("daily_limit", "cpu_hour_cents"):
        if k in b:
            try:
                v = int(b[k])
                assert 0 <= v <= 10_000_000
            except (TypeError, ValueError, AssertionError):
                return jsonify(error="Enter a whole number of 0 or more."), 400
            put(k, v)
    db.session.commit()
    return ops()


def _prices_dir():
    return current_app.config["DATA"] / "prices"


@bp.get("/api/admin/prices")
@owner
def prices_list():
    return jsonify(files=marketdata.CsvSource(_prices_dir()).info())


@bp.post("/api/admin/prices")
@owner_fresh
def prices_upload():
    """Owner uploads real candles exported from their own platform. Licence for the data is the owner's."""
    market = (request.form.get("market") or "").upper()
    if market not in pipeline.MARKET_NAMES:
        return jsonify(error="Choose one of the supported markets."), 400
    tz = None   # blank: automatic (HistData -5, others 0)
    if (request.form.get("tz") or "").strip():
        try:
            tz = float(request.form["tz"])
            assert -14 <= tz <= 14
        except (ValueError, AssertionError):
            return jsonify(error="Time offset must be between -14 and 14 hours."), 400
    files = [(f.filename or "prices.csv", f.read()) for f in request.files.getlist("file") if f]
    if not files:
        return jsonify(error="Attach the exported .csv or .zip file."), 400
    try:
        out = marketdata.import_prices(_prices_dir(), market, files, tz)
    except UnicodeDecodeError:
        return jsonify(error="The file is not text. Export as CSV."), 400
    except ValueError as e:
        return jsonify(error=str(e)), 400
    return jsonify(out)


@bp.delete("/api/admin/prices/<market>")
@owner_fresh
def prices_delete(market):
    f = _prices_dir() / f"{market.upper()}.json"
    if market.upper() not in pipeline.MARKET_NAMES or not f.exists():
        return jsonify(error="No file for that market."), 404
    f.unlink()
    return jsonify(ok=True)


@bp.post("/api/admin/tracker/catch-up")
@owner
def catch_up_now():
    return jsonify(tracking.catch_up(current_app._get_current_object()))


def _check(item, status, detail):
    return {"item": item, "status": status, "detail": detail}


@bp.get("/api/admin/readiness")
@owner
def readiness():
    app = current_app
    data = app.config["DATA"]
    out = []
    out.append(_check("Secret key", "ok" if os.environ.get("BALDING_SECRET_KEY") else "warn",
                      "Set from BALDING_SECRET_KEY." if os.environ.get("BALDING_SECRET_KEY")
                      else "Generated and stored in the data folder. Fine for one server; include it in backups."))
    https = request.is_secure or request.headers.get("X-Forwarded-Proto") == "https"
    out.append(_check("HTTPS", "ok" if https else "blocked", "This page was loaded over HTTPS." if https
                      else "Not on HTTPS. Customers' passwords and screenshots need HTTPS before going live."))
    out.append(_check("Secure cookies", "ok" if app.config["SESSION_COOKIE_SECURE"] else "warn",
                      "On." if app.config["SESSION_COOKIE_SECURE"] else "Set BALDING_SECURE_COOKIES=1 once HTTPS works."))
    out.append(_check("Demo mode", "blocked" if app.config.get("DEMO") else "ok",
                      "ON: shows recovery links on screen and allows fictional backtest data. Turn off (BALDING_DEMO unset) for real customers."
                      if app.config.get("DEMO") else "Off."))
    bank = bool(os.environ.get("BALDING_BANK_ACCOUNT_NUMBER"))
    out.append(_check("Bank details for customers", "ok" if bank else "blocked",
                      "Set on the server (not shown here)." if bank else "Fictional demo details are shown. Set BALDING_BANK_* on the server yourself; never paste them into a chat."))
    owners = User.query.filter_by(is_owner=True).count()
    out.append(_check("Owner account", "ok" if owners == 1 else "warn", f"{owners} owner account(s)."))
    tess = shutil.which("tesseract")
    ver = subprocess.run([tess, "--version"], capture_output=True, text=True).stdout.split("\n")[0] if tess else None
    out.append(_check("Image reader (Tesseract)", "ok" if tess else "blocked", ver or "Not installed: scans will fail."))
    free = shutil.disk_usage(data).free / 1e9
    out.append(_check("Storage", "warn", f"{free:.1f} GB free in the data folder. Confirm your host keeps this folder after "
                      "restarts and redeploys (many free hosts wipe it)."))
    last = setting("backup_last")
    age = (datetime.now(timezone.utc) - datetime.fromisoformat(last)) if last else None
    out.append(_check("Backups", "ok" if age and age < timedelta(hours=26) else "blocked" if not last else "warn",
                      f"Last backup {last}." if last else "No backup yet. Run: python -m balding.manage backup"))
    out.append(_check("Password-reset email", "blocked", "No email provider connected. Use Admin → Recovery link meanwhile."))
    src = marketdata.tracking_source(app)
    out.append(_check("Licensed market data (accuracy + backtests)", "ok" if src else "blocked",
                      src.label if src else "No live feed connected. Signals stay UNVERIFIED (demo mode uses fictional data)."))
    files = marketdata.CsvSource(data / "prices").info()
    out.append(_check("Imported price files (backtests)", "ok" if files else "warn",
                      ", ".join(f"{f['market']} {f['timeframe']} {f['from'][:10]}..{f['to'][:10]}" for f in files)
                      if files else "None. Admin → Price files, or: python -m balding.manage import-prices"))
    hourly = os.environ.get("BALDING_TRACKER_HOURLY") == "1"
    out.append(_check("Scheduled outcome check", "ok" if hourly else "warn",
                      "Runs hourly inside the app." if hourly else "Not scheduled. Use Catch up now, or set BALDING_TRACKER_HOURLY=1."))
    out.append(_check("Usage limit", "ok" if int(setting("daily_limit", "0") or 0) else "warn",
                      f"{setting('daily_limit')} analyses per day." if int(setting("daily_limit", "0") or 0) else "No daily limit set."))
    out.append(_check("Pending payments", "ok", f"{Order.query.filter_by(status='PENDING').count()} waiting for review."))
    return jsonify(checks=out, ready=all(c["status"] != "blocked" for c in out))
