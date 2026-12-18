"""Scan All 18 Markets: one screenshot per market, checked before payment, 5 credits flat."""
from __future__ import annotations

import json
import uuid

from flask import Blueprint, abort, g, jsonify, request

from . import auth, jobs, money, ops, pipeline
from .models import Batch, Scan, Upload, aware, db

bp = Blueprint("batch", __name__, url_prefix="/api/batches")
ALL = [m for group in pipeline.MARKETS.values() for m, _ in group]


def precheck(user, body) -> tuple[list, list]:
    """Returns (items, problems). Checks everything the customer can fix BEFORE being asked to pay."""
    tf = body.get("timeframe")
    problems, items, seen_sha = [], [], {}
    if tf not in pipeline.TIMEFRAMES:
        return [], [{"market": None, "issue": "Choose a timeframe."}]
    given = {}
    for it in body.get("items") or []:
        m = it.get("market")
        if m not in pipeline.MARKET_NAMES:
            problems.append({"market": m, "issue": "Unknown market."})
            continue
        if m in given:
            problems.append({"market": m, "issue": "Two screenshots were assigned to this market."})
            continue
        given[m] = it
    for m in ALL:
        name = pipeline.MARKET_NAMES[m]
        it = given.get(m)
        if not it:
            problems.append({"market": m, "issue": f"Missing: add a {tf} screenshot of {name}."})
            continue
        up = db.session.get(Upload, str(it.get("upload_id", "")))
        if not up or up.user_id != user.id:
            problems.append({"market": m, "issue": "Upload not found. Add the screenshot again."})
            continue
        if up.sha256 in seen_sha:
            problems.append({"market": m, "issue": f"Same image as {pipeline.MARKET_NAMES[seen_sha[up.sha256]]}."})
        seen_sha.setdefault(up.sha256, m)
        if up.detected_market and up.detected_market != m:
            problems.append({"market": m, "issue": f"This screenshot shows {pipeline.MARKET_NAMES[up.detected_market]}."})
        if up.detected_timeframe and up.detected_timeframe != tf:
            problems.append({"market": m, "issue": f"This screenshot shows {up.detected_timeframe}, not {tf}."})
        if not up.read_checked:
            problems.append({"market": m, "issue": "Image was not checked. Add it again."})
        elif up.read_issue:
            problems.append({"market": m, "issue": f"Unreadable: {up.read_issue}"})
        htf = None
        if user.mtf_enabled and it.get("htf_upload_id"):
            htf = db.session.get(Upload, str(it["htf_upload_id"]))
            if not htf or htf.user_id != user.id:
                problems.append({"market": m, "issue": "Higher-timeframe upload not found."})
                htf = None
        items.append({"market": m, "upload": up, "htf": htf})
    return items, problems


def quote(user):
    free = user.scans_free()
    return {"price": 0 if free else jobs.BATCH_PRICE, "balance": user.credits, "free": free,
            "label": "Included — 0 credits" if free else f"Scan All 18 Markets — {jobs.BATCH_PRICE} credits"}


@bp.post("/precheck")
@auth.login_required
def check():
    _, problems = precheck(g.user, request.get_json(silent=True) or {})
    q = quote(g.user)
    enough = q["free"] or g.user.credits >= jobs.BATCH_PRICE
    return jsonify(ok=not problems, problems=problems, **q, enough=enough)


@bp.post("")
@auth.login_required
def create():
    body = request.get_json(silent=True) or {}
    op = str(body.get("op_id") or "")[:40]
    if len(op) < 8:
        return jsonify(error="Missing operation id."), 400
    existing = Batch.query.filter_by(op_id=op).first()
    if existing:  # repeated tap/request: same batch, no second charge
        if existing.user_id != g.user.id:
            abort(404)
        return jsonify(batch_id=existing.id), 200
    items, problems = precheck(g.user, body)
    if problems:
        return jsonify(error="Fix the screenshots first.", problems=problems), 400
    q = quote(g.user)
    stop = ops.gate(g.user, len(items))
    if stop:
        return jsonify(error=stop), 503
    # MTF in a batch only when higher-timeframe screenshots were actually given (the app does not ask for 36)
    b = Batch(id=uuid.uuid4().hex, op_id=op, user_id=g.user.id, timeframe=body["timeframe"], total=len(items),
              mtf=g.user.mtf_enabled and any(it["htf"] for it in items))
    db.session.add(b)
    if q["price"]:
        try:
            money.change_credits(g.user.id, -q["price"], "batch", f"batch:{b.id}", note=f"Scan All {b.timeframe}")
        except money.Refused:
            db.session.rollback()
            return jsonify(error=f"Scan All needs {jobs.BATCH_PRICE} credits.", need_credits=True), 402
        b.credits_charged = q["price"]
    for it in items:
        db.session.add(Scan(id=uuid.uuid4().hex, user_id=g.user.id, upload_id=it["upload"].id, market=it["market"],
                            timeframe=b.timeframe, billed=False, batch_id=b.id, mtf=b.mtf,
                            htf_upload_id=it["htf"].id if it["htf"] else None, confirmed_mismatch=False))
    bid = b.id
    db.session.commit()
    jobs.start_batch(bid)
    return jsonify(batch_id=bid), 202


def batch_json(b: Batch):
    scans = Scan.query.filter_by(batch_id=b.id).order_by(Scan.created_at, Scan.id).all()
    done = [s for s in scans if s.status in ("done", "failed")]
    running = next((s for s in scans if s.status == "running"), None)
    signals, no_trade, failures = [], [], []
    for s in scans:
        r = json.loads(s.result_json) if s.result_json else {}
        row = {"scan_id": s.id, "market": s.market, "market_name": pipeline.MARKET_NAMES[s.market],
               "decision": s.decision, "status": s.status}
        if s.decision in ("LONG", "SHORT"):
            signals.append({**row, "entry": r["entry"], "sl": r["sl"], "tp": r["tp"], "rr": r["rr"], "score": r["score"],
                            "mtf": (r.get("mtf") or {}).get("status")})
        elif s.status == "failed":
            failures.append({**row, "error": s.error})
        elif s.status == "done":
            no_trade.append({**row, "reason": (r.get("why_no_trade") or [r.get("fix") or ""])[0]})
    signals.sort(key=lambda x: -x["score"])
    return {"id": b.id, "status": b.status, "timeframe": b.timeframe, "total": b.total, "checked": len(done),
            "progress": f"{len(done)} of {b.total} checked", "current": pipeline.MARKET_NAMES[running.market] if running else None,
            "credits_charged": b.credits_charged, "refunded": b.refunded, "error": b.error, "mtf": b.mtf,
            "created_at": aware(b.created_at).isoformat(), "signals": signals, "no_trade": no_trade, "failures": failures}


@bp.get("/<bid>")
@auth.login_required
def get(bid):
    b = db.session.get(Batch, bid) or abort(404)
    if b.user_id != g.user.id and not g.user.is_owner:
        abort(404)
    return jsonify(batch_json(b))


@bp.get("")
@auth.login_required
def mine():
    rows = Batch.query.filter_by(user_id=g.user.id).order_by(Batch.created_at.desc()).limit(10).all()
    return jsonify(batches=[{"id": b.id, "status": b.status, "timeframe": b.timeframe, "total": b.total,
                             "created_at": aware(b.created_at).isoformat()} for b in rows])
