"""Owner dashboard API. Every route is owner-only; money and access changes need a fresh password."""
from __future__ import annotations

import json

from flask import Blueprint, abort, current_app, g, jsonify, request
from sqlalchemy import func

from . import auth, money
from .models import (AdminAdjustment, Order, ReferralClick, ReferralReward, Scan, ScanNote, User,
                     aware, db)

bp = Blueprint("admin", __name__, url_prefix="/api/admin")
owner = auth.owner_required()
owner_fresh = auth.owner_required(fresh=True)


def _iso(d):
    return aware(d).isoformat() if d else None


def _user_row(u: User):
    return {**auth.public_user(u), "valid_scans": Scan.query.filter(Scan.user_id == u.id,
                                                                     Scan.decision.in_(["LONG", "SHORT"])).count()}


@bp.get("/stats")
@owner
def stats():
    revenue = db.session.query(func.coalesce(func.sum(Order.amount_cents), 0)).filter(Order.status == "APPROVED").scalar()
    return jsonify(
        users=User.query.count(),
        valid_scans=Scan.query.filter(Scan.decision.in_(["LONG", "SHORT"])).count(),
        approved_revenue=money.rand(int(revenue)), approved_revenue_cents=int(revenue),
        pending_payments=Order.query.filter_by(status="PENDING").count(),
        failed_scans=Scan.query.filter_by(status="failed").count(),
    )


@bp.get("/orders")
@owner
def orders():
    status = request.args.get("status")
    q = Order.query
    if status:
        q = q.filter_by(status=status)
    # pending first (oldest first), then reviewed history (newest first)
    pending = Order.query.filter_by(status="PENDING").order_by(Order.submitted_at.asc()).all() if not status else []
    reviewed = (q.filter(Order.status.in_(["APPROVED", "REJECTED"])) if not status else q).order_by(Order.id.desc()).limit(100).all()
    oj = current_app.config["ORDER_JSON"]

    def row(o):
        u = db.session.get(User, o.user_id)
        reviewer = db.session.get(User, o.reviewer_id) if o.reviewer_id else None
        return {**oj(o), "payer": {"id": u.id, "username": u.username, "email": u.email},
                "reviewer": reviewer.username if reviewer else None, "bank_txn_ref": o.bank_txn_ref}
    return jsonify(pending=[row(o) for o in pending], reviewed=[row(o) for o in reviewed])


def _refusal(e):
    db.session.rollback()
    return jsonify(error=str(e)), 409


@bp.post("/orders/<int:oid>/approve")
@owner_fresh
def approve(oid):
    b = request.get_json(silent=True) or {}
    try:
        o = money.approve_order(oid, g.user, str(b.get("bank_txn_ref", "")), b.get("note"))
    except money.Refused as e:
        return _refusal(e)
    db.session.commit()
    return jsonify(order=current_app.config["ORDER_JSON"](o))


@bp.post("/orders/<int:oid>/reject")
@owner_fresh
def reject(oid):
    b = request.get_json(silent=True) or {}
    try:
        o = money.reject_order(oid, g.user, (b.get("note") or "")[:200] or None)
    except money.Refused as e:
        return _refusal(e)
    db.session.commit()
    return jsonify(order=current_app.config["ORDER_JSON"](o))


@bp.get("/users")
@owner
def users():
    q = (request.args.get("q") or "").strip()
    query = User.query
    if q:
        like = f"%{q}%"
        query = query.filter((User.username.ilike(like)) | (User.email.ilike(like)))
    return jsonify(users=[_user_row(u) for u in query.order_by(User.id.desc()).limit(50).all()])


@bp.post("/users/<int:uid>/credits")
@owner_fresh
def credits(uid):
    u = db.session.get(User, uid) or abort(404)
    b = request.get_json(silent=True) or {}
    action = b.get("action")
    try:
        amount = None if action == "reset" else int(b.get("amount"))
    except (TypeError, ValueError):
        return jsonify(error="Amount must be a whole number."), 400
    if b.get("preview"):  # before/after shown to the owner before confirming
        old = u.credits
        new = {"set": amount, "add": old + (amount or 0), "reset": 0}.get(action)
        if new is None or (amount is not None and amount < 0):
            return jsonify(error="Amount must be a whole number of 0 or more."), 400
        return jsonify(old=old, new=new)
    op = str(b.get("op_id") or "")[:60]
    if len(op) < 8:
        return jsonify(error="Missing operation id."), 400
    try:
        old, new = money.admin_credits(g.user, u, action, amount, str(b.get("reason", ""))[:200], f"admin:{op}")
    except money.Refused as e:
        return _refusal(e)
    db.session.commit()
    return jsonify(old=old, new=new, user=_user_row(u))


@bp.post("/users/<int:uid>/unlimited")
@owner_fresh
def unlimited(uid):
    u = db.session.get(User, uid) or abort(404)
    b = request.get_json(silent=True) or {}
    try:
        money.admin_unlimited(g.user, u, b.get("action"), str(b.get("reason", ""))[:200])
    except money.Refused as e:
        return _refusal(e)
    db.session.commit()
    return jsonify(user=_user_row(u))


@bp.post("/users/<int:uid>/reset-link")
@owner_fresh
def reset_link(uid):
    """Account recovery without email: the owner verifies the customer and sends this link by hand."""
    u = db.session.get(User, uid) or abort(404)
    token = auth.make_reset_token(u)
    db.session.add(AdminAdjustment(actor_id=g.user.id, user_id=u.id, field="password", action="reset_link",
                                   reason=str((request.get_json(silent=True) or {}).get("reason", "account recovery"))[:200]))
    db.session.commit()
    return jsonify(path=f"/#reset={token}", expires_minutes=30)


@bp.get("/adjustments")
@owner
def adjustments():
    rows = AdminAdjustment.query.order_by(AdminAdjustment.id.desc()).limit(200).all()
    name = lambda i: (db.session.get(User, i).username if i else None)
    return jsonify(adjustments=[{"actor": name(r.actor_id), "user": name(r.user_id), "field": r.field,
                                 "action": r.action, "old": r.old_value, "new": r.new_value, "reason": r.reason,
                                 "at": _iso(r.created_at)} for r in rows])


@bp.get("/scans")
@owner
def scans():
    q = Scan.query.filter(Scan.status == "done")
    a = request.args
    if a.get("user"):
        q = q.join(User, User.id == Scan.user_id).filter(User.username.ilike(f"%{a['user']}%"))
    for field in ("market", "timeframe", "decision"):
        if a.get(field):
            q = q.filter(getattr(Scan, field) == a[field])
    out = []
    for s in q.order_by(Scan.created_at.desc()).limit(100).all():
        r = json.loads(s.result_json or "{}")
        out.append({"id": s.id, "user": db.session.get(User, s.user_id).username, "market": s.market,
                    "timeframe": s.timeframe, "decision": s.decision, "entry": r.get("entry"), "sl": r.get("sl"),
                    "tp": r.get("tp"), "rr": r.get("rr"), "score": r.get("score"), "outcome": "UNVERIFIED",
                    "at": _iso(s.created_at), "archived": s.archived, "credits_used": s.credits_used,
                    "notes": [{"text": n.text, "at": _iso(n.created_at)} for n in
                              ScanNote.query.filter_by(scan_id=s.id).order_by(ScanNote.id).all()]})
    return jsonify(scans=out)


@bp.post("/scans/<sid>/note")
@owner
def scan_note(sid):
    s = db.session.get(Scan, sid) or abort(404)
    t = str((request.get_json(silent=True) or {}).get("text", "")).strip()[:500]
    if not t:
        return jsonify(error="Write a note."), 400
    db.session.add(ScanNote(scan_id=s.id, actor_id=g.user.id, text=t))  # original levels are never edited
    db.session.commit()
    return jsonify(ok=True)


@bp.post("/scans/<sid>/archive")
@owner_fresh
def scan_archive(sid):
    s = db.session.get(Scan, sid) or abort(404)
    reason = str((request.get_json(silent=True) or {}).get("reason", "")).strip()[:200]
    if not reason:
        return jsonify(error="A reason is required."), 400
    s.archived = True  # hidden from the customer's history only; kept for statistics and audit
    db.session.add(AdminAdjustment(actor_id=g.user.id, user_id=s.user_id, field="scan", action="archive",
                                   old_value=s.id, new_value="archived", reason=reason))
    db.session.commit()
    return jsonify(ok=True)


@bp.get("/referrals")
@owner
def referrals():
    top = (db.session.query(ReferralReward.referrer_id, func.count(ReferralReward.id), func.sum(ReferralReward.credits))
           .group_by(ReferralReward.referrer_id).order_by(func.count(ReferralReward.id).desc()).limit(10).all())
    return jsonify(clicks=ReferralClick.query.count(),
                   signups=User.query.filter(User.referred_by_id.isnot(None)).count(),
                   rewards=ReferralReward.query.count(),
                   credits_awarded=int(db.session.query(func.coalesce(func.sum(ReferralReward.credits), 0)).scalar()),
                   top=[{"username": db.session.get(User, r).username, "rewards": n, "credits": int(c)} for r, n, c in top])
