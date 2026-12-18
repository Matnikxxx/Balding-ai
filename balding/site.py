"""Position-size calculator, public site content, and owner controls for it."""
from __future__ import annotations

import json
from decimal import ROUND_FLOOR, Decimal, InvalidOperation

from flask import Blueprint, abort, g, jsonify, request

from . import auth
from .models import Scan, SiteSetting, Testimonial, User, aware, db

bp = Blueprint("site", __name__)
DEFAULT_TAGLINE = "Pure price action. Explained."

# Only instruments whose contract is a market convention: spot FX, 1 lot = 100,000 base units, 0.01-lot step.
# Metals, crypto, index and oil CFDs differ by broker, so sizing them would be a guess.
FX = {"EURUSD": "USD", "GBPUSD": "USD", "AUDUSD": "USD", "USDJPY": "JPY", "GBPJPY": "JPY", "USDCAD": "CAD"}
LOT_UNITS, LOT_STEP = Decimal(100000), Decimal("0.01")


def position_size(market, entry, sl, tp, balance_zar, risk_pct, quote_zar_rate) -> dict:
    """All inputs Decimal. Size is rounded DOWN to the tradable step; rand figures use that rounded size."""
    if market not in FX:
        return {"available": False, "message": "Position size unavailable for this instrument."}
    quote = FX[market]
    if balance_zar <= 0 or not (0 < risk_pct <= 100):
        return {"available": False, "message": "Enter a balance above 0 and a risk between 0 and 100%."}
    stop = abs(entry - sl)
    if stop == 0:
        return {"available": False, "message": "Entry and stop are equal; size cannot be calculated."}
    pip = Decimal("0.01") if quote == "JPY" else Decimal("0.0001")
    risk_zar = (balance_zar * risk_pct / 100).quantize(Decimal("0.01"))
    out = {"available": True, "quote": quote, "risk_zar": float(risk_zar), "stop_distance": float(stop),
           "stop_pips": float((stop / pip).quantize(Decimal("0.1")))}
    if quote_zar_rate is None or quote_zar_rate <= 0:
        out.update(needs_rate=True, message=f"Enter your broker's {quote}/ZAR rate to size this trade in rand.")
        return out
    lots = (risk_zar / (stop * quote_zar_rate) / LOT_UNITS / LOT_STEP).to_integral_value(rounding=ROUND_FLOOR) * LOT_STEP
    units = lots * LOT_UNITS
    out.update(lots=float(lots), units=int(units), rate=float(quote_zar_rate),
               est_loss_zar=float((units * stop * quote_zar_rate).quantize(Decimal("0.01"))),
               est_gain_zar=float((units * abs(tp - entry) * quote_zar_rate).quantize(Decimal("0.01"))))
    if lots == 0:
        out["message"] = "Your risk amount is below the smallest tradable size (0.01 lot)."
    return out


@bp.post("/api/calc")
@auth.login_required
def calc():
    b = request.get_json(silent=True) or {}
    s = db.session.get(Scan, str(b.get("scan_id", "")))
    if not s or (s.user_id != g.user.id and not g.user.is_owner) or s.decision not in ("LONG", "SHORT"):
        abort(404)
    raw = json.loads(s.result_json)["raw"]

    def d(k):
        try:
            return Decimal(str(b.get(k))) if b.get(k) not in (None, "") else None
        except InvalidOperation:
            return None
    bal, pct, rate = d("balance"), d("risk_pct"), d("rate")
    if bal is None or pct is None:
        return jsonify(error="Enter your account balance and risk percentage."), 400
    res = position_size(s.market, Decimal(str(raw["entry"])), Decimal(str(raw["sl"])), Decimal(str(raw["tp"])),
                        bal, pct, rate)
    res["note"] = ("Entry and stop are estimated from the screenshot (≈). Estimates only: actual results depend on "
                   "your fills, spread, fees and your broker's contract.")
    return jsonify(res)


# ------------------------------------------------------------------ public content

def setting(key, default=None):
    row = db.session.get(SiteSetting, key)
    return row.value if row else default


@bp.get("/api/site")
def site():
    out = {"tagline": setting("tagline", DEFAULT_TAGLINE),
           "testimonials": [{"text": t.text, "author": t.author} for t in
                            Testimonial.query.filter_by(published=True).order_by(Testimonial.id.desc()).all()]}
    if setting("show_counters") == "1":  # real counts only, shown only when the owner turns them on
        out["counters"] = {"users": User.query.count(),
                           "valid_scans": Scan.query.filter(Scan.decision.in_(["LONG", "SHORT"])).count()}
    return jsonify(out)


owner = auth.owner_required()


@bp.get("/api/admin/site")
@owner
def admin_site():
    return jsonify(tagline=setting("tagline", DEFAULT_TAGLINE), show_counters=setting("show_counters") == "1",
                   testimonials=[{"id": t.id, "text": t.text, "author": t.author, "published": t.published,
                                  "created_at": aware(t.created_at).isoformat()}
                                 for t in Testimonial.query.order_by(Testimonial.id.desc()).all()])


@bp.post("/api/admin/site")
@owner
def admin_site_update():
    b = request.get_json(silent=True) or {}
    for key, val in (("tagline", b.get("tagline")), ("show_counters", b.get("show_counters"))):
        if val is None:
            continue
        val = ("1" if val else "0") if key == "show_counters" else str(val).strip()[:120]
        if key == "tagline" and not val:
            return jsonify(error="Tagline cannot be empty."), 400
        row = db.session.get(SiteSetting, key) or SiteSetting(key=key)
        row.value = val
        db.session.add(row)
    db.session.commit()
    return admin_site()


@bp.post("/api/admin/testimonials")
@owner
def add_testimonial():
    b = request.get_json(silent=True) or {}
    text, author = str(b.get("text", "")).strip()[:600], str(b.get("author", "")).strip()[:60]
    if not text or not author:
        return jsonify(error="Add the customer's words and their name or initials."), 400
    db.session.add(Testimonial(text=text, author=author, published=False))  # hidden until the owner publishes
    db.session.commit()
    return admin_site()


@bp.post("/api/admin/testimonials/<int:tid>")
@owner
def set_testimonial(tid):
    t = db.session.get(Testimonial, tid) or abort(404)
    b = request.get_json(silent=True) or {}
    if b.get("delete"):
        db.session.delete(t)
    else:
        t.published = bool(b.get("published"))
    db.session.commit()
    return admin_site()
