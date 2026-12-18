"""Screenshot -> reader -> strategy -> result with image-pixel coordinates for every mark."""
from __future__ import annotations

from . import reader, strategy

MARKETS = {
    "Metals": [("XAUUSD", "Gold / XAUUSD"), ("XAGUSD", "Silver / XAGUSD")],
    "Forex": [("EURUSD", "EURUSD"), ("GBPUSD", "GBPUSD"), ("USDJPY", "USDJPY"), ("GBPJPY", "GBPJPY"),
              ("AUDUSD", "AUDUSD"), ("USDCAD", "USDCAD")],
    "Crypto": [("BTCUSD", "BTC/USD"), ("ETHUSD", "ETH/USD"), ("SOLUSD", "SOL/USD"), ("BNBUSD", "BNB/USD")],
    "Indices": [("SPX", "S&P 500"), ("NDX", "Nasdaq-100"), ("DJI", "Dow Jones"), ("UKX", "FTSE 100")],
    "Oil": [("WTI", "WTI crude"), ("BRENT", "Brent crude")],
}
MARKET_NAMES = {k: v for group in MARKETS.values() for k, v in group}
TIMEFRAMES = ["5M", "15M", "30M", "1H", "4H", "1D"]
HTF = {"5M": "15M", "15M": "1H", "30M": "1H", "1H": "4H", "4H": "1D"}
MTF_ADJ = 10
MTF_MAX_GAP_MIN = 15  # both screenshots must be uploaded within this many minutes


def inspect(path) -> dict:
    arr = reader.load_rgb(path)
    text, market, tf = reader.read_title(arr)
    return {"detected_market": market, "detected_timeframe": tf, "title_text": text,
            "width": int(arr.shape[1]), "height": int(arr.shape[0])}


def readability(path) -> str | None:
    """None if the reader can read the chart, else the fix to show."""
    try:
        reader.read_chart(path)
        return None
    except reader.ReadIssue as e:
        return e.fix


def run(path, market: str, timeframe: str, progress=lambda s: None, confirmed_mismatch=False, htf=None) -> dict:
    """htf: None when Multi-Timeframe Confirmation is off, else {"path": str|None, "same_session": bool}."""
    if market not in MARKET_NAMES or timeframe not in TIMEFRAMES:
        raise ValueError("unsupported market or timeframe")
    try:
        rd = reader.read_chart(path, progress)
    except reader.ReadIssue as e:
        return {"decision": "RETAKE" if e.kind == "retake" else "UNSUPPORTED", "fix": e.fix, "detail": e.detail,
                "market": market, "timeframe": timeframe, "reader_version": reader.READER_VERSION}

    mism = []
    if rd.detected_market and rd.detected_market != market:
        mism.append(f"The chart shows {MARKET_NAMES[rd.detected_market]}, but {MARKET_NAMES[market]} was selected.")
    if rd.detected_timeframe and rd.detected_timeframe != timeframe:
        mism.append(f"The chart shows {rd.detected_timeframe}, but {timeframe} was selected.")
    if mism and not confirmed_mismatch:
        return {"decision": "MISMATCH", "fix": " ".join(mism), "market": market, "timeframe": timeframe,
                "detected_market": rd.detected_market, "detected_timeframe": rd.detected_timeframe}

    cal = rd.calibration
    dd = rd.display_decimals

    def fmt(p):
        return f"{p:,.{dd}f}" if abs(p) >= 1000 else f"{p:.{dd}f}"

    progress("Checking structure")
    res = strategy.analyze(rd.candles, timeframe, rd.price_err, fmt)

    progress("Marking your chart")
    C = rd.candles
    right = rd.pane["right"]

    def px_shape(s):
        t = s["t"]
        if t == "candle":
            c = C[s["i"]]
            return {"t": "candle", "x0": c["x0"] - 3, "x1": c["x1"] + 3, "y0": c["y"]["h"] - 4, "y1": c["y"]["l"] + 4,
                    "i": s["i"]}
        if t == "swing":
            c = C[s["i"]]
            return {"t": "swing", "cx": c["x"], "cy": cal.y(s["price"]), "i": s["i"], "price": fmt(s["price"])}
        if t == "hline":
            x1 = C[s["i1"]]["x"] if s.get("i1") is not None else right
            return {"t": "hline", "x0": C[max(s["i0"], 0)]["x"], "x1": x1, "y": cal.y(s["price"]),
                    "style": s.get("style", "level"), "price": fmt(s["price"])}
        if t == "zone":
            return {"t": "zone", "x0": C[s["i0"]]["x0"], "x1": right, "y0": cal.y(s["hi"]), "y1": cal.y(s["lo"]),
                    "kind": s["kind"], "dir": s["dir"]}
        raise ValueError(t)

    out = {
        "decision": res["decision"], "market": market, "market_name": MARKET_NAMES[market], "timeframe": timeframe,
        "strategy_version": strategy.STRATEGY_VERSION, "reader_version": reader.READER_VERSION,
        "chart_time": None, "chart_time_note": "Chart time not verified from this screenshot. This is not a live quote.",
        "image": {"w": rd.width, "h": rd.height, "theme": rd.theme},
        "reading": {
            "labels": [{k: l[k] for k in ("text", "value", "kind", "y", "bbox", "used", "residual_px")} for l in rd.labels],
            "calibration": {"price_per_px": cal.px_price, "rms_px": round(cal.rms_px, 2), "label_decimals": cal.decimals,
                            "labels_used": sum(1 for l in rd.labels if l["used"])},
            "candles_read": len(C), "completed": sum(1 for c in C if c["confirmed"]),
            "last_candle": {"x0": C[-1]["x0"] - 3, "x1": C[-1]["x1"] + 3, "y0": C[-1]["y"]["h"] - 4, "y1": C[-1]["y"]["l"] + 4},
            "price_uncertainty": f"±{rd.price_err:.{dd + 1}f}", "display_decimals": dd,
            "direction_method": rd.direction_method, "pane": rd.pane, "warnings": rd.warnings,
            "detected_market": rd.detected_market, "detected_timeframe": rd.detected_timeframe,
        },
        "equilibrium": fmt(res["equilibrium"]) if "equilibrium" in res else None,
    }
    if res["decision"] == "RETAKE":
        out.update(fix=res["fix"], detail=res.get("detail"))
        return out

    # every structure break, so the user can check which candle confirmed it
    out["structure"] = [{
        "type": e["type"], "dir": e["dir"], "candle": e["i"] + 1, "swing_price": fmt(e["swing"]["price"]),
        "close": fmt(C[e["i"]]["c"]),
        "shapes": [px_shape({"t": "swing", "i": e["swing"]["i"], "price": e["swing"]["price"]}),
                   px_shape({"t": "candle", "i": e["i"]}),
                   px_shape({"t": "hline", "i0": e["swing"]["i"], "i1": e["i"], "price": e["swing"]["price"]})]}
        for e in res["events"]]

    if res["decision"] in ("LONG", "SHORT"):
        rx = C[res["retest_i"]]["x"]
        out.update(
            entry=fmt(res["entry"]), sl=fmt(res["sl"]), tp=fmt(res["tp"]), rr=res["rr"], rr_range=res["rr_range"],
            score=res["score"], score_items=res["score_items"], why=res["why"], sl_source=res["sl_source"],
            session=res["session"], approx=True,
            evidence=[dict(e, shapes=[px_shape(s) for s in e["shapes"]]) for e in res["evidence"]],
            trade_lines={"x0": rx, "x1": right, "entry": cal.y(res["entry"]), "sl": cal.y(res["sl"]),
                         "tp": cal.y(res["tp"])},
            zones=[px_shape({"t": "zone", "i0": z["i"], "lo": z["lo"], "hi": z["hi"], "kind": z["type"],
                             "dir": "bull" if res["decision"] == "LONG" else "bear"}) for z in res["zones_all"]],
            raw={"entry": res["entry"], "sl": res["sl"], "tp": res["tp"], "last": C[-1]["c"], "err": rd.price_err},
        )
    else:  # NO_TRADE
        ev = []
        w = res.get("wick_cross")
        if w:
            ev.append({"id": "wick", "label": "Wick, no close", "text":
                       f"Candle #{w['i'] + 1} wicked past ≈{fmt(w['swing']['price'])} but closed back inside.",
                       "shapes": [px_shape({"t": "swing", "i": w["swing"]["i"], "price": w["swing"]["price"]}),
                                  px_shape({"t": "candle", "i": w["i"]}),
                                  px_shape({"t": "hline", "i0": w["swing"]["i"], "i1": w["i"], "price": w["swing"]["price"]})]})
        if out["structure"]:
            s = out["structure"][-1]
            ev.append({"id": "structure", "label": f"Last {s['type']}", "text":
                       f"Candle #{s['candle']} closed {'above' if s['dir'] == 'bull' else 'below'} ≈{s['swing_price']}.",
                       "shapes": s["shapes"]})
        levels = []
        for lv in res["key_levels"]:
            i0 = max(lv.get("i", 0), 0)
            if lv.get("price") is not None:
                levels.append({"name": lv["name"], "value": "≈" + fmt(lv["price"]),
                               "shape": px_shape({"t": "hline", "i0": i0, "i1": None, "price": lv["price"],
                                                  "style": "eq" if lv["name"] == "Equilibrium" else "level"})})
            else:
                levels.append({"name": lv["name"], "value": f"≈{fmt(lv['lo'])}–{fmt(lv['hi'])}",
                               "shape": px_shape({"t": "zone", "i0": i0, "lo": lv["lo"], "hi": lv["hi"],
                                                  "kind": "OB" if "order" in lv["name"] else "FVG",
                                                  "dir": "bull" if lv["name"].startswith("Bull") else "bear"})})
        for lv in levels:
            ev.append({"id": "lvl-" + lv["name"], "label": lv["name"], "text": lv["value"], "shapes": [lv["shape"]]})
        out.update(bias=res["bias"], why_no_trade=res["why_no_trade"], wait_for=res["wait_for"], key_levels=levels,
                   rr_note=({"rr": res["rr_note"]["rr"], "target": "≈" + fmt(res["rr_note"]["target"])}
                            if res.get("rr_note") else None),
                   evidence=ev[:6])
    if htf is not None:
        progress("Checking higher timeframe")
        out["mtf"] = _mtf(out, rd, market, timeframe, htf)
        adj = out["mtf"]["adjustment"]
        if "score" in out:
            out["score_before_mtf"] = out["score"]
        if adj and "score" in out:  # applied once, after the base score was capped at 100
            out["score"] = max(0, min(100, out["score"] + adj))
            out["score_items"] = out["score_items"] + [("Higher timeframe " + ("agrees" if adj > 0 else "conflicts"), adj)]
    return out


def _mtf(out, rd, market, tf, htf) -> dict:
    """Compare the primary result with the higher timeframe's STRUCTURAL bias (last BOS/CHoCH)."""
    need = HTF.get(tf)
    base = {"primary_tf": tf, "htf_tf": need, "adjustment": 0, "htf_bias": None, "upload_id": htf.get("upload_id")}

    def nv(reason):
        return {**base, "status": "NOT_VERIFIED", "reason": reason}

    if not need:
        return {**base, "status": "NOT_APPLICABLE", "reason": "Not applicable for daily charts."}
    if not htf.get("path"):
        return nv(f"No {need} screenshot was provided.")
    try:
        h = reader.read_chart(htf["path"])
    except reader.ReadIssue as e:
        return nv(f"The {need} screenshot could not be read: {e.fix}")
    if h.detected_market and h.detected_market != market:
        return nv(f"The second screenshot shows {MARKET_NAMES[h.detected_market]}, not {MARKET_NAMES[market]}.")
    if h.detected_timeframe and h.detected_timeframe != need:
        return nv(f"The second screenshot shows {h.detected_timeframe}; a {need} chart is needed.")
    if not htf.get("same_session"):
        return nv(f"The screenshots were uploaded more than {MTF_MAX_GAP_MIN} minutes apart, so their timing is unknown.")
    # Same-moment check: both charts' last (forming) prices must agree. Then every COMPLETED higher-timeframe
    # candle closed before the primary chart's right edge, so no future price action is used.
    p_last, h_last = rd.candles[-1], h.candles[-1]
    tol = (p_last["h"] - p_last["l"]) + 3 * rd.price_err + 2 * h.price_err
    hd = h.display_decimals

    def hf(p):
        return f"{p:,.{hd}f}" if abs(p) >= 1000 else f"{p:.{hd}f}"

    if abs(h_last["c"] - p_last["c"]) > tol:
        return nv(f"The {need} chart's last price ≈{hf(h_last['c'])} does not match the {tf} chart's "
                  f"≈{hf(p_last['c'])}, so they were not taken at the same moment.")
    ctx = strategy.Ctx(h.candles, need, h.price_err, hf)
    events, *_ = strategy.structure(ctx)
    base["htf_image"] = {"w": h.width, "h": h.height}
    if not events:
        return {**base, "status": "NEUTRAL", "htf_bias": "Neutral",
                "reason": f"The {need} chart is readable but has no completed structure break: no clear bias."}
    e = events[-1]
    bias = "Bullish" if e["dir"] == "bull" else "Bearish"
    c, sw = h.candles[e["i"]], h.candles[e["swing"]["i"]]
    cal = h.calibration
    base.update(htf_bias=bias, htf_break={"type": e["type"], "candle": e["i"] + 1, "swing_price": hf(e["swing"]["price"]),
                "shapes": [{"t": "swing", "cx": sw["x"], "cy": cal.y(e["swing"]["price"]), "i": e["swing"]["i"],
                            "price": hf(e["swing"]["price"])},
                           {"t": "candle", "x0": c["x0"] - 3, "x1": c["x1"] + 3, "y0": c["y"]["h"] - 4,
                            "y1": c["y"]["l"] + 4, "i": e["i"]}]})
    detail = (f"Last {need} structure break: {e['type']} at candle #{e['i'] + 1}, "
              f"{'above' if e['dir'] == 'bull' else 'below'} ≈{hf(e['swing']['price'])}.")
    primary = {"LONG": "bull", "SHORT": "bear"}.get(out["decision"])
    if primary is None:
        return {**base, "status": "INFO", "reason": f"{detail} No score change for a NO TRADE result."}
    if primary == e["dir"]:
        return {**base, "status": "CONFIRMED", "adjustment": MTF_ADJ, "reason": f"{bias} {need} bias agrees. {detail}"}
    return {**base, "status": "CONFLICT", "adjustment": -MTF_ADJ,
            "reason": f"{bias} {need} bias opposes this {out['decision']}. {detail}"}
