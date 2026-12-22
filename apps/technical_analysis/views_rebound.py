"""Rebound Radar Service & API — Deep-Dip, Oversold & Smart-Money Reversal Scanner."""

from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.core.cache import cache
from django.db.models import Max, Sum
from rest_framework import permissions, status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.brokers.models import DailyBrokerSummary
from apps.fundamentals.models import FundamentalMetrics
from apps.prices.models import DailyPrice
from apps.technical_analysis.models import TechnicalIndicatorSnapshot


def _to_float(val: Any) -> float | None:
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, Decimal):
        return float(val)
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def compute_rebound_radar(
    *,
    stage_filter: str = "all",
    sector_filter: str = "",
    search_filter: str = "",
    sort_by: str = "score",
    min_score: int = 35,
    min_volume: int = 0,
    only_accumulating: bool = False,
    limit: int = 60,
) -> dict[str, Any]:
    """Compute Rebound Radar candidates across all NEPSE equities."""
    latest_ind_date = TechnicalIndicatorSnapshot.objects.aggregate(d=Max("trading_date"))["d"]
    latest_price_date = DailyPrice.objects.aggregate(d=Max("trading_date"))["d"]

    if not latest_ind_date:
        return {
            "as_of_date": None,
            "price_date": str(latest_price_date) if latest_price_date else None,
            "summary": {
                "total": 0,
                "rebounding": 0,
                "deep_oversold": 0,
                "near_bottom": 0,
                "accumulating": 0,
                "divergences": 0,
                "avg_drawdown_pct": 0.0,
            },
            "sectors": [],
            "results": [],
        }

    # 1. Latest indicator snapshot per security
    ind_qs = (
        TechnicalIndicatorSnapshot.objects.filter(trading_date=latest_ind_date)
        .select_related("security", "security__sector")
    )
    indicators = list(ind_qs)
    sec_ids = [ind.security_id for ind in indicators]

    # 2. Fetch last 16 daily prices per security (for fresh LTP, bounce candle & divergence low check)
    price_cutoff = (latest_price_date or latest_ind_date) - timedelta(days=45)
    recent_prices_qs = (
        DailyPrice.objects.filter(security_id__in=sec_ids, trading_date__gte=price_cutoff)
        .order_by("security_id", "-trading_date")
        .values("security_id", "trading_date", "open", "high", "low", "close", "ltp", "volume", "percentage_change")
    )
    prices_by_sec: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for row in recent_prices_qs.iterator(chunk_size=3000):
        bucket = prices_by_sec[row["security_id"]]
        if len(bucket) < 16:
            bucket.append(row)

    # 3. Fetch last 16 indicator RSI values per security (for True Bullish RSI Divergence)
    ind_cutoff = latest_ind_date - timedelta(days=45)
    rsi_hist_qs = (
        TechnicalIndicatorSnapshot.objects.filter(
            security_id__in=sec_ids,
            trading_date__gte=ind_cutoff,
            rsi_14__isnull=False,
        )
        .order_by("security_id", "-trading_date")
        .values("security_id", "trading_date", "rsi_14")
    )
    rsi_by_sec: dict[int, list[float]] = defaultdict(list)
    for row in rsi_hist_qs.iterator(chunk_size=3000):
        bucket = rsi_by_sec[row["security_id"]]
        if len(bucket) < 16:
            val = _to_float(row["rsi_14"])
            if val is not None:
                bucket.append(val)

    # 4. Broker Accumulation over last 7 recent floorsheet trading days
    latest_broker_date = DailyBrokerSummary.objects.aggregate(d=Max("trading_date"))["d"]
    broker_accum: dict[int, dict[str, Any]] = {}
    if latest_broker_date:
        broker_cutoff = latest_broker_date - timedelta(days=14)
        broker_rows = (
            DailyBrokerSummary.objects.filter(
                security_id__in=sec_ids,
                trading_date__gte=broker_cutoff,
            )
            .values("security_id", "broker_id")
            .annotate(tot_buy=Sum("buy_qty"), tot_sell=Sum("sell_qty"))
        )
        per_sec_brokers: dict[int, list[tuple[int, int]]] = defaultdict(list)
        for br in broker_rows.iterator(chunk_size=3000):
            per_sec_brokers[br["security_id"]].append((int(br["tot_buy"] or 0), int(br["tot_sell"] or 0)))

        for sid, pairs in per_sec_brokers.items():
            top_buys = sorted((b for b, _ in pairs), reverse=True)[:3]
            top_sells = sorted((s for _, s in pairs), reverse=True)[:3]
            sum_top_buy = sum(top_buys)
            sum_top_sell = sum(top_sells)
            if sum_top_buy > 0 or sum_top_sell > 0:
                ratio = (sum_top_buy / sum_top_sell) if sum_top_sell > 0 else 2.0
                broker_accum[sid] = {
                    "ratio": round(ratio, 2),
                    "net_top3_qty": sum_top_buy - sum_top_sell,
                    "is_accumulating": ratio >= 1.25 and (sum_top_buy - sum_top_sell) > 0,
                }

    # 5. Fundamentals lookup (EPS, P/E, PBV, ROE)
    fund_map: dict[int, FundamentalMetrics] = {
        fm.security_id: fm for fm in FundamentalMetrics.objects.filter(security_id__in=sec_ids)
    }

    all_candidates: list[dict[str, Any]] = []
    sector_set: set[str] = set()

    for ind in indicators:
        sec = ind.security
        recent = prices_by_sec.get(sec.id, [])
        if not recent:
            continue

        latest_p = recent[0]
        prev_p = recent[1] if len(recent) > 1 else None

        ltp = _to_float(latest_p.get("ltp") or latest_p.get("close"))
        if not ltp or ltp <= 0:
            continue

        open_p = _to_float(latest_p.get("open")) or ltp
        high_p = _to_float(latest_p.get("high")) or ltp
        low_p = _to_float(latest_p.get("low")) or ltp
        pct_chg = _to_float(latest_p.get("percentage_change")) or 0.0
        vol = int(latest_p.get("volume") or 0)

        high_52w = _to_float(ind.high_52w)
        low_52w = _to_float(ind.low_52w)
        if not high_52w or not low_52w or high_52w <= 0 or low_52w <= 0:
            continue

        eff_high_52w = max(high_52w, high_p, ltp)
        eff_low_52w = min(low_52w, low_p, ltp)

        drawdown_pct = ((eff_high_52w - ltp) / eff_high_52w) * 100.0 if eff_high_52w > 0 else 0.0
        pct_above_low = ((ltp - eff_low_52w) / eff_low_52w) * 100.0 if eff_low_52w > 0 else 0.0
        range_52w = eff_high_52w - eff_low_52w
        range_position_pct = ((ltp - eff_low_52w) / range_52w) * 100.0 if range_52w > 0 else 50.0

        rsi = _to_float(ind.rsi_14)
        percent_b = _to_float(ind.percent_b)
        bb_lower = _to_float(ind.bollinger_lower)
        sma_20 = _to_float(ind.sma_20)
        sma_50 = _to_float(ind.sma_50)
        macd_hist = _to_float(ind.macd_histogram)
        macd_line = _to_float(ind.macd_line)
        macd_sig = _to_float(ind.macd_signal)
        avg_vol_20 = _to_float(ind.avg_volume_20) or 0.0
        rel_vol = (vol / avg_vol_20) if avg_vol_20 > 0 else (_to_float(ind.relative_volume) or 0.0)

        if drawdown_pct < 15.0 and pct_above_low > 15.0 and (rsi is None or rsi > 40.0):
            continue

        score = 0.0
        signals: list[str] = []

        # 1. Deep Drawdown & Near 52W Low (max 28 pts)
        if drawdown_pct >= 40.0:
            score += 14.0
            signals.append(f"-{drawdown_pct:.0f}% from 52W High")
        elif drawdown_pct >= 28.0:
            score += 10.0
            signals.append(f"-{drawdown_pct:.0f}% from 52W High")
        elif drawdown_pct >= 18.0:
            score += 6.0

        if pct_above_low <= 5.0:
            score += 14.0
            signals.append(f"Near 52W Low (+{pct_above_low:.1f}%)")
        elif pct_above_low <= 12.0:
            score += 9.0
            signals.append(f"Bottom Zone (+{pct_above_low:.1f}% above low)")
        elif pct_above_low <= 20.0:
            score += 5.0

        # 2. Oversold Indicators (max 26 pts)
        if rsi is not None:
            if rsi <= 30.0:
                score += 16.0
                signals.append(f"RSI Oversold ({rsi:.1f})")
            elif rsi <= 38.0:
                score += 11.0
                signals.append(f"RSI Weak ({rsi:.1f})")
            elif rsi <= 45.0:
                score += 5.0

        if percent_b is not None:
            if percent_b <= 0.10:
                score += 10.0
                signals.append("Lower Bollinger Touch")
            elif percent_b <= 0.25:
                score += 6.0
        elif bb_lower is not None and ltp <= bb_lower * 1.02:
            score += 9.0
            signals.append("At Lower Bollinger Band")

        # 3. Early Reversal, Bounce & True Bullish RSI Divergence (max 30 pts)
        is_green = (ltp > open_p) or (pct_chg > 0.3)
        prev_close = _to_float(prev_p.get("close")) if prev_p else None
        candle_range = high_p - low_p
        lower_wick = min(open_p, ltp) - low_p
        is_hammer = candle_range > 0 and (lower_wick / candle_range) >= 0.45 and ltp >= open_p * 0.995

        # Bullish RSI Divergence: recent 5-day price low <= prior 6-15 day price low (+1% tolerance)
        # while recent 5-day RSI low >= prior 6-15 day RSI low + 2.0
        has_bullish_divergence = False
        rsi_series = rsi_by_sec.get(sec.id, [])
        if len(recent) >= 10 and len(rsi_series) >= 10:
            recent_lows = [_to_float(p.get("low") or p.get("close")) for p in recent[:5]]
            prior_lows = [_to_float(p.get("low") or p.get("close")) for p in recent[5:15]]
            recent_lows_clean = [x for x in recent_lows if x is not None]
            prior_lows_clean = [x for x in prior_lows if x is not None]
            if recent_lows_clean and prior_lows_clean:
                p_low_recent = min(recent_lows_clean)
                p_low_prior = min(prior_lows_clean)
                r_low_recent = min(rsi_series[:5])
                r_low_prior = min(rsi_series[5:15])
                if p_low_recent <= p_low_prior * 1.01 and r_low_recent >= r_low_prior + 2.0 and r_low_prior < 42.0:
                    has_bullish_divergence = True

        has_reversal_trigger = False
        if has_bullish_divergence:
            score += 10.0
            has_reversal_trigger = True
            signals.insert(0, "Bullish RSI Divergence")

        if is_green:
            score += 7.0
            has_reversal_trigger = True
            if rel_vol >= 1.25:
                score += 8.0
                signals.append(f"Volume Bounce ({rel_vol:.1f}x)")
            else:
                signals.append(f"Green Bounce (+{pct_chg:.1f}%)" if pct_chg > 0 else "Intraday Recovery")
        elif rel_vol > 0 and rel_vol <= 0.65:
            score += 5.0
            signals.append("Selling Exhaustion (Low Vol)")

        if is_hammer:
            score += 5.0
            has_reversal_trigger = True
            signals.append("Hammer Rejection")

        if macd_hist is not None and macd_line is not None and macd_sig is not None:
            if macd_line < 0 and macd_hist > 0:
                score += 5.0
                has_reversal_trigger = True
                signals.append("Bullish MACD Turn")
            elif prev_close and ltp > prev_close and macd_hist > -2.0:
                score += 2.0

        # 4. Smart Money (Broker Accumulation) + Fundamentals + Liquidity (max 16 pts)
        ba = broker_accum.get(sec.id)
        is_accumulating = bool(ba and ba["is_accumulating"])
        broker_ratio = ba["ratio"] if ba else None
        if is_accumulating:
            score += 8.0
            has_reversal_trigger = True
            signals.append(f"Broker Accum. ({broker_ratio:.1f}x)")

        fm = fund_map.get(sec.id)
        eps = _to_float(fm.eps) if fm else None
        pe_ratio = _to_float(fm.pe_ratio) if fm else None
        pbv = _to_float(fm.pbv) if fm else None
        if eps is not None:
            if eps > 0 and (pe_ratio is None or pe_ratio <= 45):
                score += 4.0
            elif eps < 0:
                score -= 6.0

        if avg_vol_20 >= 5000:
            score += 6.0
        elif avg_vol_20 >= 1500:
            score += 4.0
        elif avg_vol_20 >= 500:
            score += 2.0

        final_score = round(max(0.0, min(100.0, score)), 1)
        if final_score < min_score:
            continue

        if has_reversal_trigger and final_score >= 58.0:
            stage = "rebounding"
        elif (rsi is not None and rsi <= 35.0) or (percent_b is not None and percent_b <= 0.15):
            stage = "deep_oversold"
        else:
            stage = "near_bottom"

        sector_name = sec.sector.display_name if sec.sector else "Other"
        sector_set.add(sector_name)

        support_low = round(eff_low_52w, 2)
        support_high = round(min(ltp, eff_low_52w * 1.03), 2)
        bounce_target = round(sma_20 if (sma_20 and sma_20 > ltp * 1.03) else ltp * 1.10, 2)
        upside_pct = round(((bounce_target - ltp) / ltp) * 100.0, 1)
        upside_to_52w_high_pct = round(((eff_high_52w - ltp) / ltp) * 100.0, 1) if ltp > 0 else 0.0
        stop_loss_ref = eff_low_52w * 0.98
        risk_to_support_pct = round(max(((ltp - stop_loss_ref) / ltp) * 100.0, 2.0), 1)
        risk_reward_ratio = round(upside_to_52w_high_pct / risk_to_support_pct, 1)
        is_high_upside = upside_to_52w_high_pct >= 50.0 and risk_reward_ratio >= 3.0

        all_candidates.append(
            {
                "symbol": sec.symbol,
                "company_name": sec.company_name,
                "sector": sector_name,
                "ltp": round(ltp, 2),
                "percentage_change": round(pct_chg, 2),
                "price_date": str(latest_p["trading_date"]),
                "rebound_score": final_score,
                "stage": stage,
                "rsi_14": round(rsi, 2) if rsi is not None else None,
                "percent_b": round(percent_b, 3) if percent_b is not None else None,
                "bollinger_lower": round(bb_lower, 2) if bb_lower is not None else None,
                "sma_20": round(sma_20, 2) if sma_20 is not None else None,
                "sma_50": round(sma_50, 2) if sma_50 is not None else None,
                "high_52w": round(eff_high_52w, 2),
                "low_52w": round(eff_low_52w, 2),
                "drawdown_from_high_pct": round(drawdown_pct, 1),
                "pct_above_low": round(pct_above_low, 1),
                "range_position_pct": round(min(100.0, max(0.0, range_position_pct)), 1),
                "volume": vol,
                "avg_volume_20": round(avg_vol_20, 0),
                "relative_volume": round(rel_vol, 2),
                "support_zone_low": support_low,
                "support_zone_high": support_high,
                "bounce_target": bounce_target,
                "upside_to_target_pct": upside_pct,
                "upside_to_52w_high_pct": upside_to_52w_high_pct,
                "risk_to_support_pct": risk_to_support_pct,
                "risk_reward_ratio": risk_reward_ratio,
                "high_upside": is_high_upside,
                "has_bullish_divergence": has_bullish_divergence,
                "broker_accumulating": is_accumulating,
                "broker_ratio": broker_ratio,
                "eps": round(eps, 2) if eps is not None else None,
                "pe_ratio": round(pe_ratio, 2) if pe_ratio is not None else None,
                "pbv": round(pbv, 2) if pbv is not None else None,
                "signals": signals[:4],
            }
        )

    rebounding_count = sum(1 for c in all_candidates if c["stage"] == "rebounding")
    oversold_count = sum(1 for c in all_candidates if c["stage"] == "deep_oversold")
    near_bottom_count = sum(1 for c in all_candidates if c["stage"] == "near_bottom")
    accumulating_count = sum(1 for c in all_candidates if c["broker_accumulating"])
    divergence_count = sum(1 for c in all_candidates if c["has_bullish_divergence"])
    high_upside_count = sum(1 for c in all_candidates if c["high_upside"])
    avg_dd = (
        round(sum(c["drawdown_from_high_pct"] for c in all_candidates) / len(all_candidates), 1)
        if all_candidates
        else 0.0
    )

    filtered = all_candidates
    if stage_filter in ("rebounding", "deep_oversold", "near_bottom"):
        filtered = [c for c in filtered if c["stage"] == stage_filter]
    elif stage_filter == "high_upside":
        filtered = [c for c in filtered if c["high_upside"]]
    if sector_filter:
        filtered = [c for c in filtered if sector_filter in c["sector"].lower()]
    if search_filter:
        filtered = [
            c
            for c in filtered
            if search_filter in c["symbol"].lower() or search_filter in c["company_name"].lower()
        ]
    if min_volume > 0:
        filtered = [c for c in filtered if c["avg_volume_20"] >= min_volume]
    if only_accumulating:
        filtered = [c for c in filtered if c["broker_accumulating"]]

    if sort_by == "rsi":
        filtered.sort(key=lambda x: (x["rsi_14"] if x["rsi_14"] is not None else 999.0, -x["rebound_score"]))
    elif sort_by == "drawdown":
        filtered.sort(key=lambda x: (-x["drawdown_from_high_pct"], -x["rebound_score"]))
    elif sort_by == "upside":
        filtered.sort(key=lambda x: (-x["upside_to_52w_high_pct"], -x["risk_reward_ratio"]))
    elif sort_by == "volume":
        filtered.sort(key=lambda x: (-x["relative_volume"], -x["rebound_score"]))
    else:
        filtered.sort(key=lambda x: (-x["rebound_score"], x["pct_above_low"]))

    return {
        "as_of_date": str(latest_ind_date),
        "price_date": str(latest_price_date) if latest_price_date else None,
        "summary": {
            "total": len(all_candidates),
            "rebounding": rebounding_count,
            "deep_oversold": oversold_count,
            "near_bottom": near_bottom_count,
            "accumulating": accumulating_count,
            "divergences": divergence_count,
            "high_upside": high_upside_count,
            "avg_drawdown_pct": avg_dd,
        },
        "sectors": sorted(sector_set),
        "results": filtered[:limit],
    }


class ReboundRadarView(APIView):
    """Scan NEPSE equities for deeply dipped, oversold stocks showing rebound potential."""

    permission_classes = [permissions.AllowAny]

    def get(self, request: Request) -> Response:
        stage_filter = (request.query_params.get("stage") or "all").strip().lower()
        sector_filter = (request.query_params.get("sector") or "").strip().lower()
        search_filter = (request.query_params.get("search") or "").strip().lower()
        sort_by = (request.query_params.get("sort") or "score").strip().lower()
        only_accumulating = (request.query_params.get("only_accumulating") or "").strip().lower() in ("1", "true", "yes")

        try:
            min_score = max(0, min(100, int(request.query_params.get("min_score", 35))))
        except ValueError:
            min_score = 35
        try:
            min_volume = max(0, int(request.query_params.get("min_volume", 0)))
        except ValueError:
            min_volume = 0
        try:
            limit = max(1, min(150, int(request.query_params.get("limit", 60))))
        except ValueError:
            limit = 60

        cache_key = (
            f"rebound_radar_v2:{stage_filter}:{sector_filter}:{search_filter}:"
            f"{sort_by}:{min_score}:{min_volume}:{int(only_accumulating)}:{limit}"
        )
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached, status=status.HTTP_200_OK)

        data = compute_rebound_radar(
            stage_filter=stage_filter,
            sector_filter=sector_filter,
            search_filter=search_filter,
            sort_by=sort_by,
            min_score=min_score,
            min_volume=min_volume,
            only_accumulating=only_accumulating,
            limit=limit,
        )
        cache.set(cache_key, data, timeout=180)
        return Response(data, status=status.HTTP_200_OK)
