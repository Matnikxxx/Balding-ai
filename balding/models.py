"""Database records. Money in integer cents, timestamps UTC, every balance change in the ledger."""
from __future__ import annotations

from datetime import datetime, timezone

from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import CheckConstraint, UniqueConstraint, event
from sqlalchemy.engine import Engine

db = SQLAlchemy()


def now():
    return datetime.now(timezone.utc)


def aware(dt):
    """SQLite returns naive datetimes; everything stored is UTC."""
    return dt.replace(tzinfo=timezone.utc) if dt is not None and dt.tzinfo is None else dt


@event.listens_for(Engine, "connect")
def _sqlite_connect(conn, _):
    # Serialise writers: every transaction starts with BEGIN IMMEDIATE, so check-then-act
    # (balance checks, approvals, holds) cannot interleave between requests or threads.
    if conn.__class__.__module__.startswith("sqlite3"):
        conn.isolation_level = None
        cur = conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA busy_timeout=30000")
        cur.execute("PRAGMA journal_mode=WAL")
        cur.close()


@event.listens_for(Engine, "begin")
def _sqlite_begin(conn):
    if conn.dialect.name == "sqlite":
        conn.exec_driver_sql("BEGIN IMMEDIATE")


class User(db.Model):
    __table_args__ = (CheckConstraint("credits >= 0", name="credits_nonneg"),)
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(254), unique=True, nullable=False)
    username = db.Column(db.String(32), unique=True, nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    created_at = db.Column(db.DateTime, default=now, nullable=False)
    credits = db.Column(db.Integer, default=0, nullable=False)
    unlimited_until = db.Column(db.DateTime)
    is_owner = db.Column(db.Boolean, default=False, nullable=False)  # set only by `python -m balding.manage`
    ref_code = db.Column(db.String(16), unique=True, nullable=False)
    referred_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    session_version = db.Column(db.Integer, default=0, nullable=False)  # bump to log out everywhere

    def unlimited_active(self, at=None):
        return bool(self.unlimited_until and aware(self.unlimited_until) > (at or now()))

    def scans_free(self):
        return self.is_owner or self.unlimited_active()


class PasswordReset(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    token_hash = db.Column(db.String(64), unique=True, nullable=False)
    expires_at = db.Column(db.DateTime, nullable=False)
    used_at = db.Column(db.DateTime)


class CreditEntry(db.Model):
    """Append-only credit ledger. op_id makes every grant/charge idempotent."""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    op_id = db.Column(db.String(80), unique=True, nullable=False)
    delta = db.Column(db.Integer, nullable=False)
    balance_after = db.Column(db.Integer, nullable=False)
    kind = db.Column(db.String(24), nullable=False)  # scan|purchase|referral|admin_set|admin_add|admin_reset|refund
    note = db.Column(db.String(200))
    actor_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    created_at = db.Column(db.DateTime, default=now, nullable=False)


class Order(db.Model):
    __table_args__ = (CheckConstraint("amount_cents > 0", name="amount_pos"),)
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    reference = db.Column(db.String(16), unique=True, nullable=False)
    package_code = db.Column(db.String(16), nullable=False)
    package_version = db.Column(db.String(24), nullable=False)
    package_snapshot = db.Column(db.Text, nullable=False)  # immutable JSON copy of the catalogue row
    amount_cents = db.Column(db.Integer, nullable=False)
    credits = db.Column(db.Integer, default=0, nullable=False)
    days = db.Column(db.Integer, default=0, nullable=False)
    status = db.Column(db.String(16), default="AWAITING_PAYMENT", nullable=False)  # ->PENDING->APPROVED|REJECTED
    proof_id = db.Column(db.String(32))
    created_at = db.Column(db.DateTime, default=now, nullable=False)
    submitted_at = db.Column(db.DateTime)
    reviewed_at = db.Column(db.DateTime)
    reviewer_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    bank_txn_ref = db.Column(db.String(64), unique=True)  # one settled transfer can approve one order
    review_note = db.Column(db.String(200))


class ApprovalEvent(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey("order.id"), nullable=False)
    action = db.Column(db.String(16), nullable=False)
    actor_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    note = db.Column(db.String(200))
    created_at = db.Column(db.DateTime, default=now, nullable=False)


class ReferralClick(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    ref_code = db.Column(db.String(16), nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=now, nullable=False)


class ReferralReward(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    referred_user_id = db.Column(db.Integer, db.ForeignKey("user.id"), unique=True, nullable=False)
    referrer_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    order_id = db.Column(db.Integer, db.ForeignKey("order.id"), nullable=False)
    credits = db.Column(db.Integer, nullable=False)
    created_at = db.Column(db.DateTime, default=now, nullable=False)


class Notification(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    text = db.Column(db.String(300), nullable=False)
    created_at = db.Column(db.DateTime, default=now, nullable=False)
    read = db.Column(db.Boolean, default=False, nullable=False)


class AdminAdjustment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    actor_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    field = db.Column(db.String(24), nullable=False)  # credits|unlimited_until|scan
    action = db.Column(db.String(24), nullable=False)
    old_value = db.Column(db.String(64))
    new_value = db.Column(db.String(64))
    reason = db.Column(db.String(200), nullable=False)
    created_at = db.Column(db.DateTime, default=now, nullable=False)


class Upload(db.Model):
    id = db.Column(db.String(32), primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=now, nullable=False)
    sha256 = db.Column(db.String(64), nullable=False)
    width = db.Column(db.Integer, nullable=False)
    height = db.Column(db.Integer, nullable=False)
    detected_market = db.Column(db.String(16))
    detected_timeframe = db.Column(db.String(8))


class Scan(db.Model):
    id = db.Column(db.String(32), primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    upload_id = db.Column(db.String(32), db.ForeignKey("upload.id"), nullable=False)
    created_at = db.Column(db.DateTime, default=now, nullable=False)
    finished_at = db.Column(db.DateTime)
    market = db.Column(db.String(16), nullable=False)
    timeframe = db.Column(db.String(8), nullable=False)
    confirmed_mismatch = db.Column(db.Boolean, default=False, nullable=False)
    status = db.Column(db.String(16), default="queued", nullable=False)  # queued|running|done|failed
    stage = db.Column(db.String(64))
    decision = db.Column(db.String(16))
    result_json = db.Column(db.Text)
    error = db.Column(db.String(200))
    billed = db.Column(db.Boolean, default=False, nullable=False)  # False: owner/unlimited, no charge needed
    credits_used = db.Column(db.Integer, default=0, nullable=False)
    archived = db.Column(db.Boolean, default=False, nullable=False)


class ScanNote(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    scan_id = db.Column(db.String(32), db.ForeignKey("scan.id"), nullable=False, index=True)
    actor_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    text = db.Column(db.String(500), nullable=False)
    created_at = db.Column(db.DateTime, default=now, nullable=False)


class Proof(db.Model):
    """Private payment-proof image. Never in static folders, logs or caches."""
    id = db.Column(db.String(32), primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    created_at = db.Column(db.DateTime, default=now, nullable=False)
