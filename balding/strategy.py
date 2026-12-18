"""Balding AI strategy engine. Pure ICT/SMC price action on candles extracted from a screenshot.

Input: chronological candles with o/h/l/c prices and a `confirmed` flag, plus the per-price
reading uncertainty. No indicators, no symbol-based inference. Rules: see STRATEGY.md.
"""
from __future__ import annotations

STRATEGY_VERSION = "smc-1.0.0"
PIVOT_STRENGTH = {"5M": 3, "15M": 3, "30M": 4, "1H": 5, "4H": 5, "1D": 6}
TF_WORDS = {"5M": "5-minute", "15M": "15-minute", "30M": "30-minute", "1H": "1-hour", "4H": "4-hour", "1D": "daily"}
MIN_RR = 1.5
EQ_LOOKBACK = 50
SCORE = dict(bos=25, choch=10, ob=20, fvg=15, sweep=15, pd=10, displacement=10, london_ny=15, asia=8, rr3=5)


class Ctx:
    def __init__(self, candles, timeframe, err, fmt):
        self.all = candles
        self.done = [c for c in candles if c["confirmed"]]
        self.n = len(self.done)
        self.k = PIVOT_STRENGTH[timeframe]
        self.tf = timeframe
        self.err = err            # one-price reading uncertainty
        self.tol = 2 * err        # equal highs/lows tolerance
        self.fmt = fmt

    def p(self, price):
        return "≈" + self.fmt(price)


# ------------------------------------------------------------------ building blocks

def is_disp(c, direction):
    rng = c["h"] - c["l"]
    if rng <= 0:
        return False
    body = abs(c["c"] - c["o"])
    if body < 0.6 * rng:
        return False
    if direction == "bull":
        return c["c"] > c["o"] and c["c"] >= c["h"] - 0.25 * rng
    return c["c"] < c["o"] and c["c"] <= c["l"] + 0.25 * rng


def pivots(ctx: Ctx, kind: str):
    """Confirmed swing pivots. Adjacent equal-height plateaus collapse into one pivot."""
    d, k, out = ctx.done, ctx.k, []
    key = "h" if kind == "high" else "l"
    better = (lambda a, b: a > b) if kind == "high" else (lambda a, b: a < b)
    i = 0
    while i < ctx.n:
        j = i
        while j + 1 < ctx.n and abs(d[j + 1][key] - d[i][key]) <= ctx.err * 0.5:
            j += 1
        if i - k >= 0 and j + k < ctx.n:
            v = d[i][key]
            left = all(better(v, d[m][key]) for m in range(i - k, i))
            right = all(better(v, d[m][key]) for m in range(j + 1, j + k + 1))
            if left and right:
                out.append({"kind": kind, "i": i, "end": j, "price": v, "confirmed_at": j + k})
        i = j + 1
    return out


def structure(ctx: Ctx):
    """Chronological walk. Each swing can be broken once. Wick-only crosses are recorded separately."""
    d = ctx.done
    highs, lows = pivots(ctx, "high"), pivots(ctx, "low")
    events, wick_cross = [], []
    trend = None
    act = {"high": None, "low": None}
    for i in range(ctx.n):
        for p in highs + lows:
            if p["confirmed_at"] == i - 1:
                act[p["kind"]] = p
        for kind, direction in (("high", "bull"), ("low", "bear")):
            sw = act[kind]
            if not sw:
                continue
            c = d[i]
            beyond_close = c["c"] > sw["price"] if kind == "high" else c["c"] < sw["price"]
            beyond_wick = c["h"] > sw["price"] if kind == "high" else c["l"] < sw["price"]
            if beyond_close:
                margin = abs(c["c"] - sw["price"])
                etype = "CHoCH" if trend and trend != direction else "BOS"
                events.append({"dir": direction, "type": etype, "i": i, "swing": sw, "close_margin": margin})
                trend = direction
                act[kind] = None
            elif beyond_wick:
                wick_cross.append({"dir": direction, "i": i, "swing": sw})
    return events, wick_cross, highs, lows


def leg_origin(ctx: Ctx, ev):
    """Extreme candle between the broken swing and the break: the leg's origin."""
    d = ctx.done
    rng = range(ev["swing"]["i"], ev["i"] + 1)
    if ev["dir"] == "bull":
        return min(rng, key=lambda m: d[m]["l"])
    return max(rng, key=lambda m: d[m]["h"])


def zones_for(ctx: Ctx, ev):
    d, direction = ctx.done, ev["dir"]
    o = leg_origin(ctx, ev)
    disp = [m for m in range(o, ev["i"] + 1) if is_disp(d[m], direction)]
    disp_near = [m for m in disp if m >= ev["i"] - 2]
    zones = []
    if disp_near:
        first = disp[0]
        for m in range(first - 1, max(o - 3, -1), -1):
            opp = d[m]["c"] < d[m]["o"] if direction == "bull" else d[m]["c"] > d[m]["o"]
            if opp:
                lo, hi = (d[m]["l"], d[m]["o"]) if direction == "bull" else (d[m]["o"], d[m]["h"])
                if hi - lo > ctx.err:  # ignore flat blocks
                    zones.append({"type": "OB", "i": m, "created": ev["i"], "lo": lo, "hi": hi})
                break
        for j in range(max(o, 1), min(ev["i"] + 2, ctx.n - 1)):
            if not is_disp(d[j], direction):
                continue
            if direction == "bull" and d[j + 1]["l"] - d[j - 1]["h"] > 2 * ctx.err:
                zones.append({"type": "FVG", "i": j - 1, "created": j + 1, "lo": d[j - 1]["h"], "hi": d[j + 1]["l"]})
            if direction == "bear" and d[j - 1]["l"] - d[j + 1]["h"] > 2 * ctx.err:
                zones.append({"type": "FVG", "i": j - 1, "created": j + 1, "lo": d[j + 1]["h"], "hi": d[j - 1]["l"]})
    return o, disp, disp_near, zones


def sweep_before(ctx: Ctx, ev, origin, highs, lows):
    """A candle that took a pre-existing swing beyond its level and closed back, before the break."""
    d = ctx.done
    pool = lows if ev["dir"] == "bull" else highs
    for m in range(max(origin - 3, 0), ev["i"] + 1):
        for p in pool:
            if p["confirmed_at"] >= m:
                continue
            if ev["dir"] == "bull" and d[m]["l"] < p["price"] - ctx.err and d[m]["c"] > p["price"]:
                return {"i": m, "level": p}
            if ev["dir"] == "bear" and d[m]["h"] > p["price"] + ctx.err and d[m]["c"] < p["price"]:
                return {"i": m, "level": p}
    return None


def equilibrium(ctx: Ctx):
    last = ctx.done[-EQ_LOOKBACK:]
    hi, lo = max(c["h"] for c in last), min(c["l"] for c in last)
    return (hi + lo) / 2, hi, lo, ctx.n - len(last)


def targets(ctx: Ctx, direction, entry, highs, lows):
    """Unswept opposing liquidity beyond entry, as of the right edge (incl. forming candle)."""
    a = ctx.all
    out = []
    pool = highs if direction == "bull" else lows
    for p in pool:
        after = a[p["end"] + 1:]
        if direction == "bull":
            if p["price"] > entry and all(c["h"] <= p["price"] for c in after):
                out.append(p)
        else:
            if p["price"] < entry and all(c["l"] >= p["price"] for c in after):
                out.append(p)
    out.sort(key=lambda p: abs(p["price"] - entry))
    # equal highs/lows within tolerance form one level: take the outermost of the cluster
    if out:
        first = out[0]
        cluster = [p for p in out if abs(p["price"] - first["price"]) <= ctx.tol]
        best = max(cluster, key=lambda p: p["price"]) if direction == "bull" else min(cluster, key=lambda p: p["price"])
        best = dict(best, equal_count=len(cluster))
        return best, out
    return None, out


# ------------------------------------------------------------------ evaluation

def evaluate_setup(ctx: Ctx, ev, zone, origin, highs, lows, eq):
    """Return (setup | None, reason dict). Reason codes drive NO TRADE / RETAKE wording."""
    d, a, direction = ctx.done, ctx.all, ev["dir"]
    bull = direction == "bull"
    start = max(ev["i"], zone["created"]) + 1
    retest = None
    for m in range(start, ctx.n):
        c = d[m]
        if (bull and c["c"] < zone["lo"]) or (not bull and c["c"] > zone["hi"]):
            return None, {"code": "zone_invalidated", "zone": zone, "at": m}
        if (bull and c["l"] <= zone["hi"]) or (not bull and c["h"] >= zone["lo"]):
            retest = m
            break
    if retest is None:
        return None, {"code": "await_retest", "zone": zone}
    entry = zone["hi"] if bull else zone["lo"]
    if abs(entry - eq) <= ctx.err:
        return None, {"code": "retake_pd", "zone": zone}
    if (bull and entry >= eq) or (not bull and entry <= eq):
        return None, {"code": "wrong_pd", "zone": zone, "entry": entry, "eq": eq}
    if zone["type"] == "OB":
        sl, sl_src = (zone["lo"], "order-block low") if bull else (zone["hi"], "order-block high")
    else:
        rng = range(origin, zone["created"])
        sl = min(d[m]["l"] for m in rng) if bull else max(d[m]["h"] for m in rng)
        sl_src = "swing low protecting the gap" if bull else "swing high protecting the gap"
    if abs(entry - sl) <= 2 * ctx.err:
        return None, {"code": "retake_sl", "zone": zone}
    tgt, _ = targets(ctx, direction, entry, highs, lows)
    if tgt is None:
        return None, {"code": "no_target", "zone": zone, "entry": entry}
    tp = tgt["price"]
    if not ((bull and sl < entry < tp) or (not bull and tp < entry < sl)):
        return None, {"code": "geometry", "zone": zone}
    # already resolved before the right edge? (checks forming candle too)
    for c in a[retest:]:
        if (bull and c["l"] <= sl) or (not bull and c["h"] >= sl):
            return None, {"code": "stopped", "zone": zone, "sl": sl}
        if (bull and c["h"] >= tp) or (not bull and c["l"] <= tp):
            return None, {"code": "target_hit", "zone": zone, "tp": tp}
    risk, reward = abs(entry - sl), abs(tp - entry)
    rr = reward / risk
    e = ctx.err
    rr_lo = max(reward - 2 * e, 0) / (risk + 2 * e)
    rr_hi = (reward + 2 * e) / max(risk - 2 * e, 1e-12)
    if round(rr_lo, 2) < MIN_RR <= round(rr_hi, 2):
        return None, {"code": "retake_rr", "zone": zone, "rr": rr, "rr_lo": rr_lo, "rr_hi": rr_hi}
    if round(rr_hi, 2) < MIN_RR:
        return None, {"code": "low_rr", "zone": zone, "rr": rr, "tp": tp, "tgt": tgt, "entry": entry, "sl": sl}
    return {"zone": zone, "retest": retest, "entry": entry, "sl": sl, "sl_src": sl_src, "tp": tp, "target": tgt,
            "rr": rr, "rr_range": [rr_lo, rr_hi]}, {"code": "ok"}


def analyze(candles, timeframe, err, fmt, session=None):
    """Main entry. Returns dict with decision in {LONG, SHORT, NO_TRADE, RETAKE}."""
    ctx = Ctx(candles, timeframe, err, fmt)
    if ctx.n < EQ_LOOKBACK:
        return {"decision": "RETAKE", "fix": "Zoom out to show more completed candles.",
                "detail": f"{ctx.n} completed candles visible; {EQ_LOOKBACK} needed for premium/discount."}
    events, wick_cross, highs, lows = structure(ctx)
    eq, eq_hi, eq_lo, eq_from = equilibrium(ctx)
    last_dir = events[-1]["dir"] if events else None
    reasons = []
    signal = None
    # only breaks after the latest opposing break are still in play
    live = [e for e in events if e["dir"] == last_dir]
    if events:
        cut = max((i for i, e in enumerate(events) if e["dir"] != last_dir), default=-1)
        live = events[cut + 1:]
    for ev in reversed(live):
        if ev["close_margin"] <= ctx.err:
            reasons.append((ev, {"code": "retake_close"}))
            continue
        origin, disp, disp_near, zones = zones_for(ctx, ev)
        if not disp_near:
            reasons.append((ev, {"code": "no_displacement"}))
            continue
        if not zones:
            reasons.append((ev, {"code": "no_zone"}))
            continue
        for z in sorted(zones, key=lambda z: z["type"] != "OB"):
            setup, why = evaluate_setup(ctx, ev, z, origin, highs, lows, eq)
            if setup:
                signal = (ev, origin, disp_near, zones, setup)
                break
            reasons.append((ev, why))
        if signal:
            break

    base = {"strategy_version": STRATEGY_VERSION, "equilibrium": eq, "eq_range": [eq_lo, eq_hi], "eq_from": eq_from,
            "events": events, "highs": highs, "lows": lows, "wick_cross": wick_cross}
    if signal:
        return dict(base, **_signal(ctx, *signal, highs=highs, lows=lows, eq=eq, events=events, session=session))
    retake = next((w for _, w in reasons if w["code"].startswith("retake_")), None)
    if retake and reasons[0][1]["code"].startswith("retake_"):
        fixes = {"retake_close": "Zoom in on the last swing so it is clear whether a candle closed beyond it.",
                 "retake_rr": "Take a taller screenshot (or zoom in vertically) so entry, stop and target separate clearly.",
                 "retake_pd": "Zoom out slightly so the entry zone is clearly above or below the middle of the range.",
                 "retake_sl": "Zoom in vertically so the stop and entry levels separate clearly."}
        return dict(base, decision="RETAKE", fix=fixes[retake["code"]],
                    detail="The screenshot's resolution cannot settle this check.")
    return dict(base, **_no_trade(ctx, events, wick_cross, highs, lows, reasons, eq))


def _signal(ctx, ev, origin, disp_near, zones, setup, *, highs, lows, eq, events, session):
    bull = ev["dir"] == "bull"
    z = setup["zone"]
    score, items = 0, []
    score += SCORE["bos"]; items.append(("Structure break", SCORE["bos"]))
    prior_choch = ev["type"] == "CHoCH" or any(
        e["type"] == "CHoCH" and e["dir"] == ev["dir"] and e["i"] < ev["i"] for e in events)
    if prior_choch:
        score += SCORE["choch"]; items.append(("Change of character", SCORE["choch"]))
    has_ob = any(q["type"] == "OB" for q in zones)
    has_fvg = any(q["type"] == "FVG" for q in zones)
    if z["type"] == "OB" or has_ob:
        score += SCORE["ob"]; items.append(("Order block", SCORE["ob"]))
    if z["type"] == "FVG" or has_fvg:
        score += SCORE["fvg"]; items.append(("Fair value gap", SCORE["fvg"]))
    sw = sweep_before(ctx, ev, origin, highs, lows)
    if sw:
        score += SCORE["sweep"]; items.append(("Liquidity sweep", SCORE["sweep"]))
    score += SCORE["pd"]; items.append(("Discount" if bull else "Premium", SCORE["pd"]))
    score += SCORE["displacement"]; items.append(("Displacement", SCORE["displacement"]))
    if session in ("London", "New York") and ctx.tf != "1D":
        score += SCORE["london_ny"]; items.append((f"{session} timing", SCORE["london_ny"]))
    elif session == "Asia" and ctx.tf != "1D":
        score += SCORE["asia"]; items.append(("Asia timing", SCORE["asia"]))
    if setup["rr"] > 3:
        score += SCORE["rr3"]; items.append(("RR above 3", SCORE["rr3"]))
    score = min(score, 100)
    p = ctx.p
    word = "above" if bull else "below"
    tfw = TF_WORDS[ctx.tf]
    sw_txt = (f" after sweeping the {'low' if bull else 'high'} at {p(sw['level']['price'])}" if sw else "")
    why = (f"A completed {tfw} candle closed {word} the swing {'high' if bull else 'low'} at {p(ev['swing']['price'])}"
           f"{sw_txt}, with a strong displacement candle ({ev['type']}). "
           f"Price then came back into the {'bullish' if bull else 'bearish'} {_zname(z)} at {p(z['lo'])}–{ctx.fmt(z['hi'])}, "
           f"which sits in {'discount' if bull else 'premium'} (equilibrium {p(eq)}). "
           f"The nearest untaken {'high' if bull else 'low'} at {p(setup['tp'])} gives {setup['rr']:.2f}R.")
    ev_list = [
        {"id": "structure", "label": "Structure break", "text":
            f"{ev['type']}: candle #{ev['i'] + 1} closed {word} the swing at {p(ev['swing']['price'])}.",
         "shapes": [{"t": "swing", "i": ev["swing"]["i"], "price": ev["swing"]["price"]},
                    {"t": "candle", "i": ev["i"]}, {"t": "hline", "i0": ev["swing"]["i"], "i1": ev["i"], "price": ev["swing"]["price"]}]},
        {"id": "displacement", "label": "Displacement", "text":
            f"Candle #{disp_near[-1] + 1}: body is most of its range and it closed near its {'high' if bull else 'low'}.",
         "shapes": [{"t": "candle", "i": m} for m in disp_near]},
        {"id": "zone", "label": "Entry zone", "text":
            f"{'Bullish' if bull else 'Bearish'} {_zname(z)} {p(z['lo'])}–{ctx.fmt(z['hi'])}, retested by candle #{setup['retest'] + 1}.",
         "shapes": [{"t": "zone", "i0": z["i"], "lo": z["lo"], "hi": z["hi"], "kind": z["type"], "dir": ev["dir"]},
                    {"t": "candle", "i": setup["retest"]}]},
        {"id": "target", "label": "Target", "text":
            f"Nearest untaken swing {'high' if bull else 'low'} at {p(setup['tp'])}"
            + (f" ({setup['target']['equal_count']} equal levels)." if setup['target'].get('equal_count', 1) > 1 else "."),
         "shapes": [{"t": "swing", "i": setup["target"]["i"], "price": setup["tp"]},
                    {"t": "hline", "i0": setup["target"]["i"], "i1": None, "price": setup["tp"]}]},
        {"id": "pd", "label": "Discount" if bull else "Premium", "text":
            f"Entry {p(setup['entry'])} is {'below' if bull else 'above'} equilibrium {p(eq)} (middle of the last {EQ_LOOKBACK} completed candles).",
         "shapes": [{"t": "hline", "i0": ctx.n - EQ_LOOKBACK, "i1": None, "price": eq, "style": "eq"}]},
    ]
    if sw:
        ev_list.insert(1, {"id": "sweep", "label": "Liquidity sweep", "text":
            f"Candle #{sw['i'] + 1} ran the {'low' if bull else 'high'} at {p(sw['level']['price'])} and closed back {'above' if bull else 'below'} it.",
            "shapes": [{"t": "candle", "i": sw["i"]}, {"t": "swing", "i": sw["level"]["i"], "price": sw["level"]["price"]},
                       {"t": "hline", "i0": sw["level"]["i"], "i1": sw["i"], "price": sw["level"]["price"]}]})
    return {
        "decision": "LONG" if bull else "SHORT", "entry": setup["entry"], "sl": setup["sl"], "tp": setup["tp"],
        "rr": round(setup["rr"], 2), "rr_range": [round(x, 2) for x in setup["rr_range"]], "score": score,
        "score_items": items, "why": why, "evidence": ev_list[:6], "sl_source": setup["sl_src"],
        "break": {"i": ev["i"], "type": ev["type"], "swing_i": ev["swing"]["i"], "swing_price": ev["swing"]["price"]},
        "zone": z, "zones_all": zones, "retest_i": setup["retest"], "target_i": setup["target"]["i"],
        "session": session or "not verified",
    }


def _zname(z):
    return "order block" if z["type"] == "OB" else "fair value gap"


def _no_trade(ctx, events, wick_cross, highs, lows, reasons, eq):
    p, tfw = ctx.p, TF_WORDS[ctx.tf]
    last_high = max(highs, key=lambda h: h["confirmed_at"], default=None)
    last_low = max(lows, key=lambda h: h["confirmed_at"], default=None)
    bias = "Neutral"
    if events:
        bias = "Bullish" if events[-1]["dir"] == "bull" else "Bearish"
    why, wait = [], []
    # wick crosses that were never followed by a closing break
    # only crosses of the latest swing, after the latest structure break, that never got a closing break
    after = events[-1]["i"] if events else -1
    latest = {"bull": last_high, "bear": last_low}
    open_wicks = [w for w in wick_cross if w["i"] > after and w["swing"] is latest[w["dir"]]
                  and not any(e["swing"] is w["swing"] for e in events)]
    if open_wicks:
        w = open_wicks[-1]
        side = "high" if w["dir"] == "bull" else "low"
        why.append(f"The wick of candle #{w['i'] + 1} crossed the swing {side} at {p(w['swing']['price'])}, "
                   f"but no candle closed {'above' if side == 'high' else 'below'} it. A wick alone is not a break of structure.")
        wait.append(f"Wait for a completed {tfw} close {'above' if side == 'high' else 'below'} {p(w['swing']['price'])}, "
                    f"then a pullback into the order block or fair value gap left by that move.")
    if reasons:
        ev, r = reasons[0]
        bull = ev["dir"] == "bull"
        dirw = "bullish" if bull else "bearish"
        z = r.get("zone")
        code = r["code"]
        if code == "no_displacement":
            why.append(f"The {dirw} {ev['type']} at candle #{ev['i'] + 1} had no displacement candle (strong body closing near its {'high' if bull else 'low'}).")
            wait.append("Wait for a fresh break with a strong-bodied candle.")
        elif code == "no_zone":
            why.append(f"The {dirw} break at candle #{ev['i'] + 1} left no clear order block or fair value gap to enter from.")
        elif code == "await_retest":
            why.append(f"There is a {dirw} {ev['type']} at candle #{ev['i'] + 1} above {p(ev['swing']['price'])}"
                       if bull else f"There is a {dirw} {ev['type']} at candle #{ev['i'] + 1} below {p(ev['swing']['price'])}")
            why[-1] += ", but price has not yet returned to the entry zone."
            wait.append(f"Wait for price to pull back into the {dirw} {_zname(z)} at {p(z['lo'])}–{ctx.fmt(z['hi'])}"
                        f" while it stays in {'discount (below' if bull else 'premium (above'} {p(eq)}).")
        elif code == "wrong_pd":
            why.append(f"Price retested the {dirw} {_zname(z)} at {p(z['lo'])}–{ctx.fmt(z['hi'])}, but that zone is in "
                       f"{'premium' if bull else 'discount'} (equilibrium {p(eq)}). {('Longs' if bull else 'Shorts')} need {'discount' if bull else 'premium'}.")
            wait.append(f"Wait for a deeper pullback {'below' if bull else 'above'} {p(eq)} that forms a new {dirw} zone.")
        elif code == "zone_invalidated":
            why.append(f"The {dirw} {_zname(z)} at {p(z['lo'])}–{ctx.fmt(z['hi'])} was invalidated: candle #{r['at'] + 1} closed through it.")
        elif code == "stopped":
            why.append(f"The {dirw} setup already reached its stop at {p(r['sl'])}. It is no longer valid.")
        elif code == "target_hit":
            why.append(f"The {dirw} setup already reached its target at {p(r['tp'])} before the right edge. It is an old setup.")
        elif code == "no_target":
            why.append(f"No untaken swing {'high' if bull else 'low'} is visible {'above' if bull else 'below'} the entry at {p(r['entry'])}, so there is no target.")
            wait.append("Zoom out so earlier highs and lows are visible, or wait for a new swing to form.")
        elif code == "low_rr":
            why.append(f"The {dirw} setup's nearest target, the swing at {p(r['tp'])}, gives only {r['rr']:.2f}R "
                       f"(entry {p(r['entry'])}, stop {p(r['sl'])}). Minimum is {MIN_RR}R.")
            wait.append("Wait for a new entry zone closer to the stop, or a target further away that forms naturally.")
        elif code == "geometry":
            why.append("Entry, stop and target are not in a valid order for this direction.")
    if not why:
        if not events:
            why.append("No completed candle has closed beyond a confirmed swing high or low yet.")
        else:
            why.append("No qualifying setup at the right edge of the chart.")
    if not wait:
        if last_high:
            wait.append(f"Wait for a completed {tfw} close above {p(last_high['price'])} (bullish) "
                        + (f"or below {p(last_low['price'])} (bearish)." if last_low else "."))
        elif last_low:
            wait.append(f"Wait for a completed {tfw} close below {p(last_low['price'])}.")
        else:
            wait.append("Wait for a clear swing high and swing low to form.")
    levels = []
    if last_high: levels.append({"name": "Last swing high", "price": last_high["price"], "i": last_high["i"]})
    if last_low: levels.append({"name": "Last swing low", "price": last_low["price"], "i": last_low["i"]})
    levels.append({"name": "Equilibrium", "price": eq, "i": ctx.n - EQ_LOOKBACK})
    if reasons and reasons[0][1].get("zone"):
        z = reasons[0][1]["zone"]
        levels.append({"name": f"{'Bullish' if reasons[0][0]['dir'] == 'bull' else 'Bearish'} {_zname(z)}", "price": None,
                       "lo": z["lo"], "hi": z["hi"], "i": z["i"]})
    lr = reasons[0][1] if reasons else {}
    return {"decision": "NO_TRADE", "bias": bias, "why_no_trade": why, "wait_for": wait, "key_levels": levels,
            "rr_note": ({"rr": round(lr["rr"], 2), "target": lr["tp"]} if lr.get("code") == "low_rr" else None),
            "wick_cross": open_wicks[-1] if open_wicks else None}
