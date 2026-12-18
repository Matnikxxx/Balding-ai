"""Private trade journal. Only the owner of an entry can read or export it; admin analytics never read it."""
from __future__ import annotations

import csv
import io
import json
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

from flask import Blueprint, Response, abort, g, jsonify, request

from . import auth
from .models import JournalEntry, Scan, aware, db, now

bp = Blueprint("journal", __name__, url_prefix="/api/journal")
EMOTIONS = ["Confident", "Hesitant", "FOMO", "Patient", "Disciplined"]
EXIT_REASONS = ["TP", "SL", "manual"]


def _dec(v):
    try:
        return Decimal(str(v).replace(",", "").strip()) if v not in (None, "") else None
    except InvalidOperation:
        return None


def achieved_r(e: JournalEntry):
    """R from the customer's own fills, measured against the signal's stop. None when not computable."""
    fe, fx, sl = _dec(e.fill_entry), _dec(e.fill_exit), _dec(e.sig_sl)
    if e.decision != "taken" or e.state != "closed" or None in (fe, fx, sl):
        return None
    risk = (fe - sl) if e.direction == "LONG" else (sl - fe)
    if risk <= 0:
        return None
    move = (fx - fe) if e.direction == "LONG" else (fe - fx)
    return float(round(move / risk, 2))


def result(e: JournalEntry) -> str:
    if e.decision == "skipped":
        return "skipped"
    if e.decision != "taken":
        return "unlogged"
    if e.state != "closed":
        return "open"
    basis = e.pnl_cents if e.pnl_cents is not None else achieved_r(e)
    if basis is None:
        return "unknown"  # never counted as zero or as a loss
    return "win" if basis > 0 else "loss" if basis < 0 else "breakeven"


def entry_json(e: JournalEntry):
    return {"id": e.id, "scan_id": e.scan_id, "signal_at": aware(e.signal_at).isoformat(), "market": e.market,
            "timeframe": e.timeframe, "direction": e.direction,
            "signal": {"entry": e.sig_entry, "sl": e.sig_sl, "tp": e.sig_tp},  # read-only scanner levels
            "decision": e.decision, "state": e.state, "fill_entry": e.fill_entry, "fill_exit": e.fill_exit,
            "quantity": e.quantity, "fees": None if e.fees_cents is None else e.fees_cents / 100,
            "pnl": None if e.pnl_cents is None else e.pnl_cents / 100, "exit_reason": e.exit_reason,
            "notes": e.notes, "emotion": e.emotion, "achieved_r": achieved_r(e), "result": result(e),
            "updated_at": aware(e.updated_at).isoformat()}


def summarize(entries) -> dict:
    rows = [(e, result(e), achieved_r(e)) for e in entries]
    count = lambda k: sum(1 for _, r, _ in rows if r == k)
    wins, losses = count("win"), count("loss")
    pnl_known = [e.pnl_cents for e, _, _ in rows if e.pnl_cents is not None and e.decision == "taken"]
    rs = [r for _, _, r in rows if r is not None]
    closed = [(e, r) for e, res, r in rows if res in ("win", "loss", "breakeven")]

    def key(item):
        e, r = item
        return (e.pnl_cents is not None, e.pnl_cents if e.pnl_cents is not None else (r or 0))
    best = max(closed, key=key, default=None)
    worst = min(closed, key=key, default=None)

    def breakdown(attr):
        d = defaultdict(lambda: {"count": 0, "wins": 0, "losses": 0})
        for e, res, _ in rows:
            k = getattr(e, attr) or "—"
            d[k]["count"] += 1
            d[k]["wins"] += res == "win"
            d[k]["losses"] += res == "loss"
        return dict(d)
    return {
        "total": len(rows), "taken": sum(1 for e, *_ in rows if e.decision == "taken"), "skipped": count("skipped"),
        "open": count("open"), "closed": len(closed) + count("unknown"), "wins": wins, "losses": losses,
        "breakeven": count("breakeven"), "unknown_result": count("unknown"),
        "win_rate": round(100 * wins / (wins + losses), 1) if wins + losses else None,
        "win_rate_denominator": wins + losses,
        "net_pnl": sum(pnl_known) / 100 if pnl_known else None, "net_pnl_trades": len(pnl_known),
        "avg_r": round(sum(rs) / len(rs), 2) if rs else None, "avg_r_trades": len(rs),
        "best": entry_json(best[0]) if best else None, "worst": entry_json(worst[0]) if worst else None,
        "by_market": breakdown("market"), "by_emotion": breakdown("emotion"),
    }


def _filtered():
    q = JournalEntry.query.filter_by(user_id=g.user.id)
    a = request.args
    if a.get("market"):
        q = q.filter_by(market=a["market"])
    if a.get("timeframe"):
        q = q.filter_by(timeframe=a["timeframe"])
    for k, op in (("from", "__ge__"), ("to", "__le__")):
        if a.get(k):
            try:
                d = datetime.fromisoformat(a[k]).replace(tzinfo=timezone.utc)
            except ValueError:
                abort(400)
            if k == "to":
                d = d.replace(hour=23, minute=59, second=59)
            q = q.filter(getattr(JournalEntry.signal_at, op)(d))
    rows = q.order_by(JournalEntry.signal_at.desc()).all()
    if a.get("result"):
        rows = [e for e in rows if result(e) == a["result"]]
    return rows


@bp.get("")
@auth.login_required
def list_entries():
    rows = _filtered()
    return jsonify(entries=[entry_json(e) for e in rows], summary=summarize(rows),
                   emotions=EMOTIONS, exit_reasons=EXIT_REASONS)


@bp.post("")
@auth.login_required
def log_trade():
    sid = str((request.get_json(silent=True) or {}).get("scan_id", ""))
    s = db.session.get(Scan, sid)
    if not s or s.user_id != g.user.id or s.decision not in ("LONG", "SHORT"):
        abort(404)
    existing = JournalEntry.query.filter_by(user_id=g.user.id, scan_id=sid).first()
    if existing:
        return jsonify(entry=entry_json(existing)), 200
    r = json.loads(s.result_json)
    e = JournalEntry(user_id=g.user.id, scan_id=sid, signal_at=s.created_at, market=s.market, timeframe=s.timeframe,
                     direction=s.decision, sig_entry=r["entry"], sig_sl=r["sl"], sig_tp=r["tp"])
    db.session.add(e)
    db.session.commit()
    return jsonify(entry=entry_json(e)), 201


@bp.post("/<int:eid>")
@auth.login_required
def update(eid):
    e = db.session.get(JournalEntry, eid)
    if not e or e.user_id != g.user.id:
        abort(404)
    b = request.get_json(silent=True) or {}

    def bad(msg):
        return jsonify(error=msg), 400
    if "decision" in b:
        if b["decision"] not in ("taken", "skipped", None):
            return bad("Choose taken or skipped.")
        e.decision = b["decision"]
    if "state" in b:
        if b["state"] not in ("open", "closed", None):
            return bad("Choose open or closed.")
        e.state = b["state"]
    for k in ("fill_entry", "fill_exit", "quantity"):
        if k in b:
            v = _dec(b[k])
            if b[k] not in (None, "") and (v is None or v <= 0):
                return bad(f"{k.replace('_', ' ').capitalize()} must be a positive number.")
            setattr(e, k, None if v is None else str(v))
    for k, col, allow_negative in (("fees", "fees_cents", False), ("pnl", "pnl_cents", True)):
        if k in b:
            v = _dec(b[k])
            if b[k] not in (None, "") and (v is None or (v < 0 and not allow_negative)):
                return bad(f"{k.upper() if k == 'pnl' else 'Fees'} must be a number in rand.")
            setattr(e, col, None if v is None else int((v * 100).to_integral_value()))
    if "exit_reason" in b:
        if b["exit_reason"] not in EXIT_REASONS + [None, ""]:
            return bad("Exit reason must be TP, SL or manual.")
        e.exit_reason = b["exit_reason"] or None
    if "emotion" in b:
        if b["emotion"] not in EMOTIONS + [None, ""]:
            return bad("Choose one of the listed emotions.")
        e.emotion = b["emotion"] or None
    if "notes" in b:
        n = str(b["notes"] or "")
        if len(n) > 500:
            return bad("Notes can be at most 500 characters.")
        e.notes = n or None
    if e.decision == "skipped":  # a skipped trade has no fills or P&L
        e.state = e.fill_entry = e.fill_exit = e.quantity = e.exit_reason = None
        e.fees_cents = e.pnl_cents = None
    e.updated_at = now()
    db.session.commit()
    return jsonify(entry=entry_json(e))


@bp.post("/<int:eid>/delete")
@auth.login_required
def delete(eid):
    e = db.session.get(JournalEntry, eid)
    if not e or e.user_id != g.user.id:
        abort(404)
    db.session.delete(e)
    db.session.commit()
    return jsonify(ok=True)


@bp.get("/export.csv")
@auth.login_required
def export():
    buf = io.StringIO()
    w = csv.writer(buf)
    cols = ["signal_at", "market", "timeframe", "direction", "signal_entry", "signal_sl", "signal_tp", "decision",
            "state", "fill_entry", "fill_exit", "quantity", "fees_zar", "pnl_zar_broker_reported", "exit_reason",
            "achieved_r", "result", "emotion", "notes"]
    w.writerow(cols)
    for e in _filtered():
        j = entry_json(e)
        row = [j["signal_at"], e.market, e.timeframe, e.direction, e.sig_entry, e.sig_sl, e.sig_tp, e.decision, e.state,
               e.fill_entry, e.fill_exit, e.quantity, j["fees"], j["pnl"], e.exit_reason, j["achieved_r"], j["result"],
               e.emotion, e.notes]
        # neutralise spreadsheet formulas in free text
        w.writerow(["'" + str(v) if isinstance(v, str) and v[:1] in "=+-@" else ("" if v is None else v) for v in row])
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=balding-journal.csv",
                             "Cache-Control": "no-store, private"})
