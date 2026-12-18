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
    mtf_enabled = db.Column(db.Boolean, default=False, nullable=False, server_default="0")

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
    read_issue = db.Column(db.String(200))  # Scan All pre-check: None = readable or not checked
    read_checked = db.Column(db.Boolean, default=False, nullable=False, server_default="0")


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
    mtf = db.Column(db.Boolean, default=False, nullable=False, server_default="0")  # setting recorded per scan
    htf_upload_id = db.Column(db.String(32), db.ForeignKey("upload.id"))
    batch_id = db.Column(db.String(32), db.ForeignKey("batch.id"), index=True)
    canonical_id = db.Column(db.String(32), db.ForeignKey("canonical_signal.id"), index=True)
    cpu_ms = db.Column(db.Integer, default=0, nullable=False, server_default="0")  # operator cost, not customer credits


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



class Batch(db.Model):
    """Scan All: one flat charge, items are Scan rows with batch_id."""
    id = db.Column(db.String(32), primary_key=True)
    op_id = db.Column(db.String(40), unique=True, nullable=False)  # a double tap cannot create/charge twice
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    timeframe = db.Column(db.String(8), nullable=False)
    status = db.Column(db.String(16), default="running", nullable=False)  # running|done|failed
    total = db.Column(db.Integer, nullable=False)
    credits_charged = db.Column(db.Integer, default=0, nullable=False)
    refunded = db.Column(db.Boolean, default=False, nullable=False)
    mtf = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=now, nullable=False)
    finished_at = db.Column(db.DateTime)
    error = db.Column(db.String(200))


class JournalEntry(db.Model):
    """Private journal. Signal levels are a read-only copy; fills are the customer's own records."""
    __table_args__ = (UniqueConstraint("user_id", "scan_id", name="one_entry_per_signal"),)
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    scan_id = db.Column(db.String(32), db.ForeignKey("scan.id"), nullable=False)
    created_at = db.Column(db.DateTime, default=now, nullable=False)
    updated_at = db.Column(db.DateTime, default=now, nullable=False)
    signal_at = db.Column(db.DateTime, nullable=False)
    market = db.Column(db.String(16), nullable=False)
    timeframe = db.Column(db.String(8), nullable=False)
    direction = db.Column(db.String(8), nullable=False)
    sig_entry = db.Column(db.String(32), nullable=False)
    sig_sl = db.Column(db.String(32), nullable=False)
    sig_tp = db.Column(db.String(32), nullable=False)
    decision = db.Column(db.String(8))          # taken|skipped
    state = db.Column(db.String(8))             # open|closed
    fill_entry = db.Column(db.String(32))       # decimal strings: exact as typed
    fill_exit = db.Column(db.String(32))
    quantity = db.Column(db.String(32))
    fees_cents = db.Column(db.Integer)
    pnl_cents = db.Column(db.Integer)           # net P&L in rand cents as reported by the broker
    exit_reason = db.Column(db.String(8))       # TP|SL|manual
    notes = db.Column(db.String(500))
    emotion = db.Column(db.String(16))


class SiteSetting(db.Model):
    key = db.Column(db.String(40), primary_key=True)
    value = db.Column(db.String(300))


class Testimonial(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    text = db.Column(db.String(600), nullable=False)
    author = db.Column(db.String(60), nullable=False)
    published = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=now, nullable=False)


class CanonicalSignal(db.Model):
    """One independent prediction. Many customers uploading the same setup share one record; their Scan rows are
    the customer history. Levels are immutable after creation; only the tracking fields change."""
    id = db.Column(db.String(32), primary_key=True)
    strategy_version = db.Column(db.String(24), nullable=False)
    market = db.Column(db.String(16), nullable=False, index=True)
    timeframe = db.Column(db.String(8), nullable=False)
    direction = db.Column(db.String(8), nullable=False)
    entry = db.Column(db.Numeric(18, 8), nullable=False)
    sl = db.Column(db.Numeric(18, 8), nullable=False)
    tp = db.Column(db.Numeric(18, 8), nullable=False)
    rr = db.Column(db.Float, nullable=False)
    score = db.Column(db.Integer, nullable=False)
    last_price = db.Column(db.Numeric(18, 8))      # chart's last price, to check the screenshot was current
    price_err = db.Column(db.Float)
    chart_time = db.Column(db.DateTime)            # not readable from screenshots yet
    published_at = db.Column(db.DateTime, nullable=False, index=True)
    first_scan_id = db.Column(db.String(32), nullable=False)
    evidence_json = db.Column(db.Text, nullable=False)
    demo = db.Column(db.Boolean, default=False, nullable=False)  # demo/fictional: never in public accuracy
    status = db.Column(db.String(16), default="UNVERIFIED", nullable=False, index=True)
    status_reason = db.Column(db.String(300))
    source = db.Column(db.String(40))
    fill_price = db.Column(db.Numeric(18, 8))
    filled_at = db.Column(db.DateTime)
    closed_at = db.Column(db.DateTime)
    realized_r = db.Column(db.Float)
    last_close = db.Column(db.Numeric(18, 8))      # last source close processed (marks an expired open trade)
    checked_until = db.Column(db.DateTime)         # checkpoint: every source candle before this was processed
    updated_at = db.Column(db.DateTime, default=now, nullable=False)


class Backtest(db.Model):
    id = db.Column(db.String(32), primary_key=True)
    op_id = db.Column(db.String(40), unique=True, nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    market = db.Column(db.String(16), nullable=False)
    timeframe = db.Column(db.String(8), nullable=False)
    mtf = db.Column(db.Boolean, default=False, nullable=False)
    period_days = db.Column(db.Integer, nullable=False)
    source = db.Column(db.String(40), nullable=False)
    demo = db.Column(db.Boolean, default=False, nullable=False)
    coverage_json = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(16), default="running", nullable=False)  # running|done|failed
    progress = db.Column(db.Integer, default=0, nullable=False)  # checkpoint: bars evaluated so far
    total = db.Column(db.Integer, default=0, nullable=False)
    state_json = db.Column(db.Text)                # checkpoint state (open trade, cooldown, trades so far)
    report_json = db.Column(db.Text)
    credits_charged = db.Column(db.Integer, default=0, nullable=False)
    refunded = db.Column(db.Boolean, default=False, nullable=False)
    cpu_ms = db.Column(db.Integer, default=0, nullable=False)
    error = db.Column(db.String(200))
    created_at = db.Column(db.DateTime, default=now, nullable=False)
    finished_at = db.Column(db.DateTime)


def migrate():
    """Additive migrations: create new tables, add new columns to existing ones. Never drops or rewrites data."""
    db.create_all()
    with db.engine.begin() as conn:  # one connection: the inspector and the DDL share its write lock
        insp = db.inspect(conn)
        for table in db.metadata.sorted_tables:
            have = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name in have:
                    continue
                ddl = f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {col.type.compile(conn.dialect)}'
                if col.server_default is not None:
                    ddl += f" NOT NULL DEFAULT {col.server_default.arg}"
                conn.exec_driver_sql(ddl)
