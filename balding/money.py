"""Server-side catalogue, credit ledger, orders, Unlimited and referrals.

All functions run inside the caller's transaction (BEGIN IMMEDIATE, see models.py) and do not
commit. Callers commit once, so a grant, its ledger row and its audit row land together or not at all.
"""
from __future__ import annotations

import json
import secrets
from datetime import timedelta

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from .models import (AdminAdjustment, ApprovalEvent, CreditEntry, Notification, Order, ReferralReward, User, aware,
                     db, now)

CATALOGUE_VERSION = "2026-12-v1"
# code, name, price (cents ZAR), credits, days
PACKAGES = [
    {"code": "STARTER", "name": "Starter", "cents": 10000, "credits": 10, "days": 0},
    {"code": "PRO", "name": "Pro", "cents": 40000, "credits": 50, "days": 0},
    {"code": "GOLD", "name": "Gold", "cents": 70000, "credits": 100, "days": 0},
    {"code": "ELITE", "name": "Elite", "cents": 120000, "credits": 150, "days": 0},
    {"code": "DIAMOND", "name": "Diamond", "cents": 200000, "credits": 280, "days": 0},
    {"code": "UNLIMITED", "name": "Unlimited", "cents": 80000, "credits": 0, "days": 30},
]
PKG = {p["code"]: p for p in PACKAGES}
REFERRAL_CREDITS = 5
MAX_BALANCE = 1_000_000


def rand(cents: int) -> str:
    return f"R{cents // 100:,}" + (f".{cents % 100:02d}" if cents % 100 else "")


def catalogue():
    """Per-credit and saving vs Starter are derived, never typed by hand."""
    starter = PKG["STARTER"]
    out = []
    for p in PACKAGES:
        row = dict(p, price=rand(p["cents"]), version=CATALOGUE_VERSION)
        if p["credits"]:
            per = p["cents"] / p["credits"]
            row["per_credit"] = f"R{per / 100:.2f}" + (" approx." if p["cents"] % p["credits"] else "")
            saving = p["credits"] * starter["cents"] / starter["credits"] - p["cents"]
            row["saving"] = rand(int(saving)) if saving > 0 else None
        out.append(row)
    credit_rows = [r for r in out if r["credits"]]
    cheapest = min(credit_rows, key=lambda r: r["cents"] / r["credits"])["code"]
    largest = max(credit_rows, key=lambda r: r["credits"])["code"]
    for r in out:
        r["label"] = "Cheapest per credit" if r["code"] == cheapest else "Largest pack" if r["code"] == largest else None
    return out


class Refused(Exception):
    pass


# ------------------------------------------------------------------ ledger

def change_credits(user_id: int, delta: int, kind: str, op_id: str, note=None, actor_id=None) -> int | None:
    """Atomic conditional update + ledger row. Returns new balance, or None if op_id was already applied.
    Raises Refused if the balance would go negative."""
    if db.session.query(CreditEntry.id).filter_by(op_id=op_id).first():
        return None
    res = db.session.execute(text("UPDATE user SET credits = credits + :d WHERE id = :u AND credits + :d >= 0 "
                                  "AND credits + :d <= :mx"), {"d": delta, "u": user_id, "mx": MAX_BALANCE})
    if res.rowcount != 1:
        raise Refused("Not enough credits.")
    bal = db.session.execute(text("SELECT credits FROM user WHERE id = :u"), {"u": user_id}).scalar_one()
    db.session.add(CreditEntry(user_id=user_id, op_id=op_id, delta=delta, balance_after=bal, kind=kind, note=note,
                               actor_id=actor_id))
    db.session.flush()
    db.session.expire_all()
    return bal


def notify(user_id, text_):
    db.session.add(Notification(user_id=user_id, text=text_))


# ------------------------------------------------------------------ orders

def new_reference() -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O/1/I confusion when typing in a banking app
    return "BAI-" + "".join(secrets.choice(alphabet) for _ in range(6))


def create_order(user: User, code: str) -> Order:
    p = PKG.get(code)
    if not p:
        raise Refused("Unknown package.")
    snap = dict(p, version=CATALOGUE_VERSION, price=rand(p["cents"]))
    for _ in range(5):
        ref = new_reference()
        if not Order.query.filter_by(reference=ref).first():
            break
    o = Order(user_id=user.id, reference=ref, package_code=code, package_version=CATALOGUE_VERSION,
              package_snapshot=json.dumps(snap), amount_cents=p["cents"], credits=p["credits"], days=p["days"])
    db.session.add(o)
    db.session.flush()
    return o


def extend_unlimited(user: User, days: int, at=None):
    at = at or now()
    start = max(aware(user.unlimited_until) or at, at)  # early renewal keeps unused days
    user.unlimited_until = start + timedelta(days=days)
    return user.unlimited_until


def approve_order(order_id: int, reviewer: User, bank_txn_ref: str, note: str | None = None) -> Order:
    bank_txn_ref = (bank_txn_ref or "").strip().upper()
    if len(bank_txn_ref) < 4:
        raise Refused("Enter the bank transaction reference you matched in your bank statement.")
    # conditional status flip: a second tap, tab or request finds 0 rows and grants nothing
    res = db.session.execute(text("UPDATE \"order\" SET status='APPROVED', reviewed_at=:t, reviewer_id=:r, "
                                  "review_note=:n WHERE id=:id AND status='PENDING'"),
                             {"t": now(), "r": reviewer.id, "n": note, "id": order_id})
    if res.rowcount != 1:
        raise Refused("This order is not pending (already reviewed or not yet submitted).")
    try:
        db.session.execute(text("UPDATE \"order\" SET bank_txn_ref=:b WHERE id=:id"), {"b": bank_txn_ref, "id": order_id})
        db.session.flush()
    except IntegrityError:
        raise Refused("That bank transaction already approved another order.")
    db.session.expire_all()
    o = db.session.get(Order, order_id)
    u = db.session.get(User, o.user_id)
    snap = json.loads(o.package_snapshot)
    if o.credits:
        change_credits(u.id, o.credits, "purchase", f"order:{o.id}", note=f"{snap['name']} {o.reference}",
                       actor_id=reviewer.id)
    if o.days:
        until = extend_unlimited(u, o.days)
        notify(u.id, f"Unlimited active until {until:%Y-%m-%d %H:%M} UTC.")
    db.session.add(ApprovalEvent(order_id=o.id, action="APPROVE", actor_id=reviewer.id, note=bank_txn_ref))
    notify(u.id, f"Payment approved: {snap['name']} ({o.reference}).")
    _maybe_referral_reward(u, o)
    return o


def reject_order(order_id: int, reviewer: User, note: str | None = None) -> Order:
    res = db.session.execute(text("UPDATE \"order\" SET status='REJECTED', reviewed_at=:t, reviewer_id=:r, "
                                  "review_note=:n WHERE id=:id AND status='PENDING'"),
                             {"t": now(), "r": reviewer.id, "n": note, "id": order_id})
    if res.rowcount != 1:
        raise Refused("This order is not pending.")
    db.session.expire_all()
    o = db.session.get(Order, order_id)
    db.session.add(ApprovalEvent(order_id=o.id, action="REJECT", actor_id=reviewer.id, note=note))
    notify(o.user_id, f"Payment not approved for {o.reference}." + (f" Reason: {note}" if note else ""))
    return o


def _maybe_referral_reward(u: User, o: Order):
    if not u.referred_by_id or u.referred_by_id == u.id:
        return
    first = Order.query.filter(Order.user_id == u.id, Order.status == "APPROVED", Order.id != o.id).count() == 0
    if not first or ReferralReward.query.filter_by(referred_user_id=u.id).first():
        return
    db.session.add(ReferralReward(referred_user_id=u.id, referrer_id=u.referred_by_id, order_id=o.id,
                                  credits=REFERRAL_CREDITS))
    db.session.flush()  # unique referred_user_id: a race cannot award twice
    change_credits(u.referred_by_id, REFERRAL_CREDITS, "referral", f"ref:{u.id}", note=f"{u.username}'s first purchase")
    notify(u.referred_by_id, f"Referral reward: {u.username} made a first purchase. +{REFERRAL_CREDITS} credits.")


# ------------------------------------------------------------------ owner adjustments

def admin_credits(actor: User, user: User, action: str, amount: int, reason: str, op_id: str) -> tuple[int, int]:
    if not reason or not reason.strip():
        raise Refused("A reason is required.")
    if action not in ("set", "add", "reset") or (action != "reset" and (amount is None or amount < 0)):
        raise Refused("Amount must be a whole number of 0 or more.")
    old = user.credits
    new = {"set": amount, "add": old + (amount or 0), "reset": 0}[action]
    if new > MAX_BALANCE:
        raise Refused(f"Balance cannot exceed {MAX_BALANCE:,}.")
    bal = change_credits(user.id, new - old, f"admin_{action}", op_id, note=reason, actor_id=actor.id)
    if bal is None:
        raise Refused("This adjustment was already applied.")
    db.session.add(AdminAdjustment(actor_id=actor.id, user_id=user.id, field="credits", action=action,
                                   old_value=str(old), new_value=str(bal), reason=reason.strip()))
    return old, bal


def admin_unlimited(actor: User, user: User, action: str, reason: str):
    if not reason or not reason.strip():
        raise Refused("A reason is required.")
    old = aware(user.unlimited_until)
    if action == "extend":
        extend_unlimited(user, 30)
    elif action == "revoke":
        user.unlimited_until = now()
    else:
        raise Refused("Unknown action.")
    db.session.add(AdminAdjustment(actor_id=actor.id, user_id=user.id, field="unlimited_until", action=action,
                                   old_value=old.isoformat() if old else None,
                                   new_value=aware(user.unlimited_until).isoformat(), reason=reason.strip()))
    notify(user.id, "Unlimited extended by 30 days." if action == "extend" else "Unlimited access ended.")
