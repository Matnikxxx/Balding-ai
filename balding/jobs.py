"""Background analysis jobs. Jobs live in the database, so a refresh or reconnect finds the same job,
and a restart resumes Scan All batches instead of losing them."""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import timedelta

from flask import current_app

from . import money, pipeline, tracking
from .models import Batch, Scan, Upload, User, aware, db, now

_slots = threading.Semaphore(2)
BATCH_PRICE = 5


def upload_path(app, uid):
    return app.config["DATA"] / "uploads" / f"{uid}.png"


def htf_arg(app, s: Scan):
    """MTF input for a scan, or None when the setting was off for it."""
    if not s.mtf:
        return None
    if not s.htf_upload_id:
        return {"path": None}
    p, h = db.session.get(Upload, s.upload_id), db.session.get(Upload, s.htf_upload_id)
    gap = abs(aware(h.created_at) - aware(p.created_at))
    return {"path": upload_path(app, h.id), "upload_id": h.id,
            "same_session": gap <= timedelta(minutes=pipeline.MTF_MAX_GAP_MIN)}


def run_scan(app, scan_id: str):
    with app.app_context():
        s = db.session.get(Scan, scan_id)

        def progress(stage):
            s.stage = stage
            db.session.commit()

        with _slots:
            t0 = time.thread_time()
            s.status = "running"
            progress("Reading price scale")
            try:
                if os.environ.get("BALDING_SIMULATE_OUTAGE") == "1":
                    raise RuntimeError("simulated outage")
                res = pipeline.run(upload_path(app, s.upload_id), s.market, s.timeframe, progress,
                                   s.confirmed_mismatch, htf=htf_arg(app, s))
                s.result_json, s.decision, s.status = json.dumps(res), res["decision"], "done"
                if res["decision"] in ("LONG", "SHORT"):
                    tracking.link_scan(s, res, demo=bool(app.config.get("DEMO")))
                u = db.session.get(User, s.user_id)
                # single scans: charge exactly 1, only for a saved LONG/SHORT, in the same commit as the result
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
            s.cpu_ms = int((time.thread_time() - t0) * 1000)  # operator's processing cost, recorded per job
            db.session.commit()


def start_scan(scan_id: str):
    """Call only after commit; takes the id because touching an expired object reopens a write transaction."""
    app = current_app._get_current_object()
    db.session.close()
    if app.config["INLINE"]:
        run_scan(app, scan_id)
    else:
        threading.Thread(target=run_scan, args=(app, scan_id), daemon=True).start()


def run_batch(app, batch_id: str):
    with app.app_context():
        try:
            if os.environ.get("BALDING_SIMULATE_BATCH_CRASH") == "1":
                raise RuntimeError("simulated batch crash")
            ids = [sid for (sid,) in db.session.query(Scan.id).filter(Scan.batch_id == batch_id,
                                                                     Scan.status.in_(["queued", "running"]))
                   .order_by(Scan.created_at, Scan.id).all()]
            db.session.close()
            for sid in ids:
                run_scan(app, sid)  # an item's own failure is shown as a failed item; the batch still completes
            b = db.session.get(Batch, batch_id)
            b.status, b.finished_at = "done", now()
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            app.logger.error("batch %s failed: %s", batch_id, type(e).__name__)
            fail_batch(batch_id, "The batch could not finish.")


def fail_batch(batch_id: str, error: str):
    """Terminal failure: refund the flat charge exactly once (unique ledger op id)."""
    b = db.session.get(Batch, batch_id)
    b.status, b.error, b.finished_at = "failed", error, now()
    for s in Scan.query.filter(Scan.batch_id == batch_id, Scan.status.in_(["queued", "running"])).all():
        s.status, s.error = "failed", error
    if b.credits_charged and not b.refunded:
        money.change_credits(b.user_id, b.credits_charged, "refund", f"batch-refund:{b.id}", note="Scan All refund")
        b.refunded = True
        money.notify(b.user_id, f"Scan All did not finish. {b.credits_charged} credits were refunded.")
    db.session.commit()


def start_batch(batch_id: str):
    app = current_app._get_current_object()
    db.session.close()
    if app.config["INLINE"]:
        run_batch(app, batch_id)
    else:
        threading.Thread(target=run_batch, args=(app, batch_id), daemon=True).start()


def recover(app):
    """On startup: single scans that were mid-flight failed honestly; batches resume where they stopped."""
    resume = []
    with app.app_context():
        for s in Scan.query.filter(Scan.status.in_(["queued", "running"])).all():
            if s.batch_id:
                s.status = "queued"
            else:
                s.status, s.error = "failed", "The server restarted before this analysis finished."
        resume = [b.id for b in Batch.query.filter_by(status="running").all()]
        db.session.commit()
    for bid in resume:
        if app.config["INLINE"]:
            run_batch(app, bid)
        else:
            threading.Thread(target=run_batch, args=(app, bid), daemon=True).start()
