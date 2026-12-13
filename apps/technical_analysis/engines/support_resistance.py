"""Automatic Support & Resistance Detection Engine for NEPSE OHLCV data.

Pure deterministic quantitative engine — no AI guesses or hardcoded levels.
Supports:
- Wilder ATR (14) dynamic zone thickness & clustering tolerance
- Configurable sensitivity presets (low, medium, high, custom)
- Multi-timeframe resampling from daily candles (1D, 1W, 1M) without fabricating intraday bars
- Distinct touch counting with reversal separation
- Volume confirmation vs 20-bar rolling average
- Transparent 0-100 strength scoring (Very Strong / Strong / Moderate / Weak)
- Breakout, breakdown, retest, false breakout, and role reversal detection
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any


@dataclass
class OHLCVBar:
    trading_date: date
    open: float
    high: float
    low: float
    close: float
    volume: float


@dataclass
class SensitivityConfig:
    name: str
    lookback_left: int
    lookback_right: int
    cluster_atr_mult: float
    cluster_pct_fallback: float
    zone_half_atr_mult: float
    min_touches: int = 1
    volume_confirm_ratio: float = 1.25


SENSITIVITY_PRESETS: dict[str, SensitivityConfig] = {
    "low": SensitivityConfig(
        name="low",
        lookback_left=5,
        lookback_right=5,
        cluster_atr_mult=0.90,
        cluster_pct_fallback=0.025,
        zone_half_atr_mult=0.35,
        min_touches=2,
        volume_confirm_ratio=1.35,
    ),
    "medium": SensitivityConfig(
        name="medium",
        lookback_left=3,
        lookback_right=3,
        cluster_atr_mult=0.60,
        cluster_pct_fallback=0.016,
        zone_half_atr_mult=0.25,
        min_touches=1,
        volume_confirm_ratio=1.25,
    ),
    "high": SensitivityConfig(
        name="high",
        lookback_left=2,
        lookback_right=2,
        cluster_atr_mult=0.40,
        cluster_pct_fallback=0.010,
        zone_half_atr_mult=0.18,
        min_touches=1,
        volume_confirm_ratio=1.15,
    ),
}


def get_sensitivity_config(
    sensitivity: str = "medium",
    custom_lookback: int | None = None,
    custom_atr_mult: float | None = None,
    custom_min_touches: int | None = None,
) -> SensitivityConfig:
    key = (sensitivity or "medium").lower()
    base = SENSITIVITY_PRESETS.get(key, SENSITIVITY_PRESETS["medium"])
    if key != "custom":
        return base
    lb = max(1, min(15, int(custom_lookback or 3)))
    mult = max(0.15, min(2.0, float(custom_atr_mult or 0.60)))
    mt = max(1, min(10, int(custom_min_touches or 1)))
    return SensitivityConfig(
        name="custom",
        lookback_left=lb,
        lookback_right=lb,
        cluster_atr_mult=mult,
        cluster_pct_fallback=min(0.05, mult * 0.025),
        zone_half_atr_mult=max(0.10, mult * 0.42),
        min_touches=mt,
        volume_confirm_ratio=1.25,
    )


def resample_bars(bars: list[OHLCVBar], timeframe: str) -> list[OHLCVBar]:
    """Resample daily OHLCV bars into 1D, 1W (ISO week), or 1M (calendar month).
    Handles NEPSE market holidays naturally by grouping actual trading sessions.
    """
    tf = timeframe.upper()
    if tf == "1D" or not bars:
        return bars

    grouped: list[OHLCVBar] = []
    current_key: tuple[int, int] | None = None
    bucket: list[OHLCVBar] = []

    def flush():
        if not bucket:
            return
        grouped.append(
            OHLCVBar(
                trading_date=bucket[-1].trading_date,
                open=bucket[0].open,
                high=max(b.high for b in bucket),
                low=min(b.low for b in bucket),
                close=bucket[-1].close,
                volume=sum(b.volume for b in bucket),
            )
        )

    for b in bars:
        if tf == "1W":
            iso = b.trading_date.isocalendar()
            key = (iso[0], iso[1])
        elif tf == "1M":
            key = (b.trading_date.year, b.trading_date.month)
        else:
            key = (b.trading_date.year, b.trading_date.toordinal())

        if current_key is not None and key != current_key:
            flush()
            bucket = []
        current_key = key
        bucket.append(b)

    flush()
    return grouped


def calculate_atr_series(bars: list[OHLCVBar], period: int = 14) -> list[float]:
    """Wilder's Average True Range."""
    n = len(bars)
    if n == 0:
        return []
    tr = [0.0] * n
    tr[0] = max(bars[0].high - bars[0].low, 0.0)
    for i in range(1, n):
        prev_c = bars[i - 1].close
        tr[i] = max(
            bars[i].high - bars[i].low,
            abs(bars[i].high - prev_c),
            abs(bars[i].low - prev_c),
        )
    atr = [0.0] * n
    if n <= period:
        running = 0.0
        for i in range(n):
            running += tr[i]
            atr[i] = running / (i + 1)
        return atr

    first_atr = sum(tr[:period]) / period
    for i in range(period):
        atr[i] = first_atr
    prev = first_atr
    for i in range(period, n):
        prev = (prev * (period - 1) + tr[i]) / period
        atr[i] = prev
    return atr


def calculate_rolling_avg_volume(bars: list[OHLCVBar], period: int = 20) -> list[float]:
    n = len(bars)
    out = [0.0] * n
    running = 0.0
    for i in range(n):
        running += bars[i].volume
        if i >= period:
            running -= bars[i - period].volume
            out[i] = running / period
        else:
            out[i] = running / (i + 1)
    return out


@dataclass
class SwingPoint:
    index: int
    trading_date: date
    price: float
    kind: str  # "high" or "low"
    volume_ratio: float


def detect_swing_points(
    bars: list[OHLCVBar],
    avg_vols: list[float],
    left: int,
    right: int,
) -> list[SwingPoint]:
    n = len(bars)
    swings: list[SwingPoint] = []
    if n < left + right + 1:
        return swings

    for i in range(left, n - right):
        hi = bars[i].high
        lo = bars[i].low
        is_swing_high = (
            all(hi >= bars[j].high for j in range(i - left, i))
            and all(hi >= bars[j].high for j in range(i + 1, i + right + 1))
            and bars[i - 1].high < hi
            and any(bars[j].high < hi for j in range(i + 1, min(n, i + right + 6)))
        )
        is_swing_low = (
            all(lo <= bars[j].low for j in range(i - left, i))
            and all(lo <= bars[j].low for j in range(i + 1, i + right + 1))
            and bars[i - 1].low > lo
            and any(bars[j].low > lo for j in range(i + 1, min(n, i + right + 6)))
        )
        vol_ratio = (bars[i].volume / avg_vols[i]) if avg_vols[i] > 0 else 1.0
        if is_swing_high:
            swings.append(SwingPoint(i, bars[i].trading_date, hi, "high", vol_ratio))
        if is_swing_low:
            swings.append(SwingPoint(i, bars[i].trading_date, lo, "low", vol_ratio))
    return swings


def cluster_swings(
    swings: list[SwingPoint],
    tolerance: float,
    half_thickness: float,
) -> list[dict[str, Any]]:
    """Cluster nearby swing prices into non-overlapping rectangular zones."""
    if not swings:
        return []
    ordered = sorted(swings, key=lambda s: s.price)
    clusters: list[list[SwingPoint]] = [[ordered[0]]]
    for s in ordered[1:]:
        anchor = sum(p.price for p in clusters[-1]) / len(clusters[-1])
        if abs(s.price - anchor) <= tolerance:
            clusters[-1].append(s)
        else:
            clusters.append([s])

    zones: list[dict[str, Any]] = []
    for cl in clusters:
        prices = [p.price for p in cl]
        mid = sum(prices) / len(prices)
        raw_lo = min(prices)
        raw_hi = max(prices)
        lower = min(raw_lo, mid - half_thickness)
        upper = max(raw_hi, mid + half_thickness)
        # Prevent overly thick zones (> 2.5 * tolerance)
        max_width = max(tolerance * 1.4, half_thickness * 2.2)
        if upper - lower > max_width:
            lower = mid - max_width / 2
            upper = mid + max_width / 2
        high_votes = sum(1 for p in cl if p.kind == "high")
        low_votes = len(cl) - high_votes
        initial_type = "resistance" if high_votes >= low_votes else "support"
        zones.append({
            "lower": max(0.01, round(lower, 2)),
            "upper": round(upper, 2),
            "midpoint": round((lower + upper) / 2, 2),
            "initial_type": initial_type,
            "swings": cl,
        })

    # Merge any overlapping zones after thickness expansion
    zones.sort(key=lambda z: z["lower"])
    merged: list[dict[str, Any]] = []
    for z in zones:
        if merged and z["lower"] <= merged[-1]["upper"]:
            prev = merged[-1]
            all_swings = prev["swings"] + z["swings"]
            mid = sum(p.price for p in all_swings) / len(all_swings)
            lo = min(prev["lower"], z["lower"])
            hi = max(prev["upper"], z["upper"])
            max_width = max(tolerance * 1.5, half_thickness * 2.4)
            if hi - lo > max_width:
                lo = mid - max_width / 2
                hi = mid + max_width / 2
            high_votes = sum(1 for p in all_swings if p.kind == "high")
            prev["lower"] = max(0.01, round(lo, 2))
            prev["upper"] = round(hi, 2)
            prev["midpoint"] = round((prev["lower"] + prev["upper"]) / 2, 2)
            prev["initial_type"] = "resistance" if high_votes >= (len(all_swings) - high_votes) else "support"
            prev["swings"] = all_swings
        else:
            merged.append(z)
    return merged


def evaluate_zone(
    zone: dict[str, Any],
    bars: list[OHLCVBar],
    atr_series: list[float],
    avg_vols: list[float],
    timeframe: str,
    cfg: SensitivityConfig,
) -> dict[str, Any]:
    """Evaluate distinct touches, reaction magnitudes, volume confirmation,
    breakout/breakdown/retest/false-breakout events, role reversal, and transparent score.
    """
    lower = zone["lower"]
    upper = zone["upper"]
    mid = zone["midpoint"]
    n = len(bars)
    last_close = bars[-1].close
    current_atr = atr_series[-1] if atr_series else max(last_close * 0.015, 0.5)
    min_escape = max(current_atr * 0.35, (upper - lower) * 0.4)

    # 1. Distinct touch counting (requires candle separation / exit before counting next touch)
    touches: list[dict[str, Any]] = []
    in_zone = False
    last_touch_idx = -10
    min_bar_gap = 3 if timeframe == "1D" else 2

    for i, b in enumerate(bars):
        intersects = b.low <= upper and b.high >= lower
        if intersects and not in_zone and (i - last_touch_idx) >= min_bar_gap:
            # Measure reaction magnitude over the next up-to-6 bars
            future = bars[i : min(n, i + 7)]
            up_move = (max(f.high for f in future) - mid) / mid * 100.0 if mid > 0 else 0.0
            down_move = (mid - min(f.low for f in future)) / mid * 100.0 if mid > 0 else 0.0
            reaction_pct = max(up_move, down_move)

            # Volume ratio on reaction bar (max of i-1..i+1 vs 20-bar avg)
            v_ratios = [
                (bars[k].volume / avg_vols[k])
                for k in range(max(0, i - 1), min(n, i + 2))
                if avg_vols[k] > 0
            ]
            vol_ratio = max(v_ratios) if v_ratios else 1.0

            touches.append({
                "index": i,
                "date": b.trading_date.isoformat(),
                "reaction_pct": round(reaction_pct, 2),
                "volume_ratio": round(vol_ratio, 2),
                "volume_confirmed": vol_ratio >= cfg.volume_confirm_ratio,
            })
            in_zone = True
            last_touch_idx = i
        elif in_zone:
            # Exit zone when close moves clearly outside
            if b.close > upper + min_escape or b.close < lower - min_escape:
                in_zone = False

    touch_count = len(touches)
    vol_confirmed_touches = sum(1 for t in touches if t["volume_confirmed"])
    max_vol_ratio = max((t["volume_ratio"] for t in touches), default=1.0)
    avg_reaction_pct = (
        sum(t["reaction_pct"] for t in touches) / touch_count if touch_count > 0 else 0.0
    )
    first_date = touches[0]["date"] if touches else bars[0].trading_date.isoformat()
    last_date = touches[-1]["date"] if touches else bars[-1].trading_date.isoformat()
    last_idx = touches[-1]["index"] if touches else 0
    first_idx = touches[0]["index"] if touches else 0

    # 2. Breakout / Breakdown / Retest / False Breakout / Role Reversal detection
    # Inspect recent 40 bars (or full history for weekly/monthly)
    original_type = zone["initial_type"]
    current_type = "support" if last_close >= mid else "resistance"
    role_reversed = False
    breakout_status = "intact"
    breakout_confirmed = False
    breakout_date: str | None = None
    breakout_volume_confirmed = False

    look_start = max(first_idx + 1, n - (45 if timeframe == "1D" else 20))
    for i in range(look_start, n):
        prev_c = bars[i - 1].close
        curr_c = bars[i].close
        vol_r = (bars[i].volume / avg_vols[i]) if avg_vols[i] > 0 else 1.0
        vol_ok = vol_r >= cfg.volume_confirm_ratio

        # Resistance breakout: close crosses above upper
        if prev_c <= upper and curr_c > upper:
            # Check if false breakout (closed back below upper within 3 bars)
            next_bars = bars[i + 1 : min(n, i + 4)]
            reverted = any(nb.close < upper for nb in next_bars)
            if reverted and last_close <= upper:
                breakout_status = "false_breakout"
                breakout_confirmed = False
                breakout_date = bars[i].trading_date.isoformat()
                breakout_volume_confirmed = vol_ok
            elif last_close > upper:
                # Check for retest after breakout
                retested = any(nb.low <= upper + current_atr * 0.2 and nb.close >= lower for nb in bars[i + 1 :])
                breakout_status = "breakout_retest" if retested else "resistance_breakout"
                breakout_confirmed = True
                breakout_date = bars[i].trading_date.isoformat()
                breakout_volume_confirmed = vol_ok
                if original_type == "resistance":
                    role_reversed = True
                    current_type = "support"

        # Support breakdown: close crosses below lower
        elif prev_c >= lower and curr_c < lower:
            next_bars = bars[i + 1 : min(n, i + 4)]
            reverted = any(nb.close > lower for nb in next_bars)
            if reverted and last_close >= lower:
                breakout_status = "false_breakdown"
                breakout_confirmed = False
                breakout_date = bars[i].trading_date.isoformat()
                breakout_volume_confirmed = vol_ok
            elif last_close < lower:
                retested = any(nb.high >= lower - current_atr * 0.2 and nb.close <= upper for nb in bars[i + 1 :])
                breakout_status = "breakdown_retest" if retested else "support_breakdown"
                breakout_confirmed = True
                breakout_date = bars[i].trading_date.isoformat()
                breakout_volume_confirmed = vol_ok
                if original_type == "support":
                    role_reversed = True
                    current_type = "resistance"

    # Potential breakout/breakdown if latest bar wicks outside without close confirmation
    if breakout_status == "intact":
        last_b = bars[-1]
        if current_type == "resistance" and last_b.high > upper and last_b.close <= upper:
            breakout_status = "potential_breakout"
        elif current_type == "support" and last_b.low < lower and last_b.close >= lower:
            breakout_status = "potential_breakdown"

    # 3. Transparent 0-100 Strength Score (before HTF bonus)
    # Touches: up to 30 pts (6 pts per touch, max 5 touches)
    touch_pts = min(30, touch_count * 6)
    # Reaction magnitude: up to 20 pts
    reaction_pts = min(20, int(round(avg_reaction_pct * 2.2)))
    # Volume confirmation: up to 20 pts
    vol_pts = min(20, vol_confirmed_touches * 6 + (4 if max_vol_ratio >= 1.8 else 0))
    # Recency & Historical Span: up to 15 pts
    bars_since_last = max(0, (n - 1) - last_idx)
    recency_pts = 9 if bars_since_last <= 20 else 6 if bars_since_last <= 60 else 3 if bars_since_last <= 150 else 1
    span_bars = max(0, last_idx - first_idx)
    hist_pts = 6 if span_bars >= 120 else 4 if span_bars >= 45 else 2 if span_bars >= 15 else 0
    recency_hist_pts = min(15, recency_pts + hist_pts)

    reasons: list[str] = []
    reasons.append(f"{touch_count} distinct price reaction" + ("s" if touch_count != 1 else ""))
    if avg_reaction_pct >= 2.0:
        reasons.append(f"Avg reversal magnitude {avg_reaction_pct:.1f}%")
    if vol_confirmed_touches > 0:
        reasons.append(f"Volume confirmed on {vol_confirmed_touches}/{touch_count} touches (peak {max_vol_ratio:.1f}x avg)")
    if span_bars >= 45:
        reasons.append(f"Historically significant ({first_date} to {last_date})")
    if role_reversed:
        reasons.append(f"Role reversal: broken {original_type} now acting as {current_type}")

    distance_pct = round(((mid - last_close) / last_close) * 100.0, 2) if last_close > 0 else 0.0
    is_historical = abs(distance_pct) > 25.0

    return {
        "id": f"auto-{timeframe.lower()}-{current_type}-{int(round(mid * 100))}",
        "zone_type": current_type,
        "original_type": original_type,
        "role_reversed": role_reversed,
        "lower_price": lower,
        "upper_price": upper,
        "midpoint": mid,
        "timeframe": timeframe.upper(),
        "touch_count": touch_count,
        "volume_confirmed": vol_confirmed_touches > 0,
        "volume_confirmed_touches": vol_confirmed_touches,
        "max_volume_ratio": round(max_vol_ratio, 2),
        "avg_reaction_pct": round(avg_reaction_pct, 2),
        "first_reaction_date": first_date,
        "last_reaction_date": last_date,
        "breakout_status": breakout_status,
        "breakout_confirmed": breakout_confirmed,
        "breakout_date": breakout_date,
        "breakout_volume_confirmed": breakout_volume_confirmed,
        "distance_pct": distance_pct,
        "is_historical": is_historical,
        "htf_confirmed": False,
        "htf_timeframes": [],
        "score_breakdown": {
            "touches": touch_pts,
            "reaction_magnitude": reaction_pts,
            "volume_confirmation": vol_pts,
            "recency_and_history": recency_hist_pts,
            "higher_timeframe": 0,
        },
        "strength_score": touch_pts + reaction_pts + vol_pts + recency_hist_pts,
        "strength_label": "Weak",
        "reasons": reasons,
        "is_manual": False,
    }


def classify_strength(score: int) -> str:
    if score >= 75:
        return "Very Strong"
    if score >= 55:
        return "Strong"
    if score >= 35:
        return "Moderate"
    return "Weak"


def detect_support_resistance(
    daily_bars: list[OHLCVBar],
    sensitivity: str = "medium",
    timeframes: list[str] | None = None,
    include_historical: bool = True,
    custom_lookback: int | None = None,
    custom_atr_mult: float | None = None,
    custom_min_touches: int | None = None,
    max_zones_per_tf: int = 12,
) -> dict[str, Any]:
    """Run full multi-timeframe Support & Resistance detection on daily OHLCV bars."""
    requested_tfs = [tf.upper() for tf in (timeframes or ["1D", "1W", "1M"])]
    valid_tfs = [tf for tf in requested_tfs if tf in ("1D", "1W", "1M")]
    if not valid_tfs:
        valid_tfs = ["1D"]

    if len(daily_bars) < 10:
        return {
            "zones": [],
            "atr_14": 0.0,
            "latest_close": daily_bars[-1].close if daily_bars else 0.0,
            "latest_date": daily_bars[-1].trading_date.isoformat() if daily_bars else None,
            "available_timeframes": valid_tfs,
            "intraday_available": False,
            "sensitivity": sensitivity,
        }

    cfg = get_sensitivity_config(
        sensitivity=sensitivity,
        custom_lookback=custom_lookback,
        custom_atr_mult=custom_atr_mult,
        custom_min_touches=custom_min_touches,
    )

    daily_atr = calculate_atr_series(daily_bars, 14)
    latest_atr = round(daily_atr[-1], 2) if daily_atr else 0.0
    latest_close = round(daily_bars[-1].close, 2)
    latest_date = daily_bars[-1].trading_date.isoformat()

    zones_by_tf: dict[str, list[dict[str, Any]]] = {}

    for tf in valid_tfs:
        tf_bars = resample_bars(daily_bars, tf)
        if len(tf_bars) < cfg.lookback_left + cfg.lookback_right + 3:
            zones_by_tf[tf] = []
            continue

        atr_series = calculate_atr_series(tf_bars, min(14, max(5, len(tf_bars) // 3)))
        avg_vols = calculate_rolling_avg_volume(tf_bars, min(20, max(5, len(tf_bars) // 2)))
        cur_atr = atr_series[-1] if atr_series else 0.0
        cur_price = tf_bars[-1].close
        tolerance = max(cur_atr * cfg.cluster_atr_mult, cur_price * cfg.cluster_pct_fallback)
        half_thickness = max(cur_atr * cfg.zone_half_atr_mult, cur_price * 0.004)

        swings = detect_swing_points(tf_bars, avg_vols, cfg.lookback_left, cfg.lookback_right)
        raw_zones = cluster_swings(swings, tolerance=tolerance, half_thickness=half_thickness)

        evaluated: list[dict[str, Any]] = []
        for rz in raw_zones:
            ev = evaluate_zone(rz, tf_bars, atr_series, avg_vols, tf, cfg)
            if ev["touch_count"] < cfg.min_touches:
                continue
            if not include_historical and ev["is_historical"]:
                continue
            evaluated.append(ev)

        zones_by_tf[tf] = evaluated

    # Higher-timeframe confluence bonus (1W / 1M confirms 1D; 1M confirms 1W)
    htf_order = {"1D": ["1W", "1M"], "1W": ["1M"], "1M": []}
    all_zones: list[dict[str, Any]] = []
    for tf in valid_tfs:
        higher_tfs = htf_order.get(tf, [])
        tf_zones = zones_by_tf.get(tf, [])
        for z in tf_zones:
            confirmed_tfs: list[str] = []
            for htf in higher_tfs:
                for hz in zones_by_tf.get(htf, []):
                    if z["lower_price"] <= hz["upper_price"] and z["upper_price"] >= hz["lower_price"]:
                        confirmed_tfs.append(htf)
                        break
            if confirmed_tfs:
                htf_pts = 15 if len(confirmed_tfs) >= 2 else 10
                z["htf_confirmed"] = True
                z["htf_timeframes"] = confirmed_tfs
                z["score_breakdown"]["higher_timeframe"] = htf_pts
                z["strength_score"] = min(100, z["strength_score"] + htf_pts)
                z["reasons"].append(f"Confirmed on higher timeframe ({', '.join(confirmed_tfs)})")
            z["strength_label"] = classify_strength(z["strength_score"])

        # Select well-spaced, non-cluttered top zones (min separation >= 1.8 * ATR or 3.5% of price)
        min_gap = max(latest_atr * 1.8, latest_close * 0.035)
        tf_zones.sort(key=lambda item: (-item["strength_score"], abs(item["distance_pct"])))
        picked_sup: list[dict[str, Any]] = []
        picked_res: list[dict[str, Any]] = []
        for cand in tf_zones:
            bucket = picked_sup if cand["zone_type"] == "support" else picked_res
            if len(bucket) >= max(3, max_zones_per_tf // 3):
                continue
            if any(abs(cand["midpoint"] - ex["midpoint"]) < min_gap for ex in bucket):
                continue
            # Also avoid overlapping the opposite bucket right around current price
            other = picked_res if cand["zone_type"] == "support" else picked_sup
            if any(cand["lower_price"] <= ex["upper_price"] and cand["upper_price"] >= ex["lower_price"] for ex in other):
                continue
            bucket.append(cand)
        all_zones.extend(picked_res + picked_sup)

    all_zones.sort(key=lambda item: (abs(item["distance_pct"]), -item["strength_score"]))

    return {
        "zones": all_zones,
        "atr_14": latest_atr,
        "latest_close": latest_close,
        "latest_date": latest_date,
        "bars_analyzed": len(daily_bars),
        "available_timeframes": ["1D", "1W", "1M"],
        "intraday_available": False,
        "sensitivity": cfg.name,
    }
