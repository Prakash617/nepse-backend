"""Autonomous AI Paper Trading Engine (NEPSE AI Alpha Fund).

Completely isolated from user paper trading accounts and existing API keys.
- Default mode: 0-token Quant Engine (Rebound Radar + RSI/MACD + Risk-Reward + Official NEPSE fees).
- Optional LLM mode: uses dedicated AI_FUND_API_KEY (strictly max 1 compact JSON call per daily cycle).
"""

from __future__ import annotations

import json
import logging
import os
from decimal import Decimal
from typing import Any

import requests
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from apps.paper_trading.models import (
    DEFAULT_VIRTUAL_CASH,
    AiFundAccount,
    AiFundPosition,
    AiFundRunLog,
    AiFundTrade,
    PaperOrder,
)
from apps.paper_trading.services import (
    _q2,
    _q4,
    calculate_buy_breakdown,
    calculate_sell_breakdown,
)
from apps.prices.models import DailyPrice
from apps.technical_analysis.models import TechnicalIndicatorSnapshot, TechnicalScoreSnapshot
from apps.technical_analysis.views_rebound import compute_rebound_radar

logger = logging.getLogger(__name__)

MIN_ORDER_CASH = Decimal("30000.00")


def get_or_create_ai_fund() -> AiFundAccount:
    fund, _ = AiFundAccount.objects.get_or_create(
        name="NEPSE AI Alpha Fund",
        defaults={"initial_cash": DEFAULT_VIRTUAL_CASH, "cash_balance": DEFAULT_VIRTUAL_CASH},
    )
    return fund


def _get_latest_ltp_map(symbols: list[str]) -> dict[str, Decimal]:
    if not symbols:
        return {}
    upper = [s.upper() for s in symbols]
    rows = (
        DailyPrice.objects.filter(security__symbol__in=upper)
        .select_related("security")
        .order_by("security__symbol", "-trading_date")
    )
    out: dict[str, Decimal] = {}
    for row in rows.iterator(chunk_size=500):
        sym = row.security.symbol.upper()
        if sym not in out:
            val = row.ltp or row.close
            if val and val > 0:
                out[sym] = Decimal(str(val))
    return out


def _get_latest_rsi_map(symbols: list[str]) -> dict[str, float]:
    if not symbols:
        return {}
    upper = [s.upper() for s in symbols]
    rows = (
        TechnicalIndicatorSnapshot.objects.filter(security__symbol__in=upper, rsi_14__isnull=False)
        .select_related("security")
        .order_by("security__symbol", "-trading_date")
    )
    out: dict[str, float] = {}
    for row in rows.iterator(chunk_size=500):
        sym = row.security.symbol.upper()
        if sym not in out and row.rsi_14 is not None:
            out[sym] = float(row.rsi_14)
    return out


def _build_balanced_candidates(held_set: set[str], limit: int = 12) -> list[dict[str, Any]]:
    """Build a profit-focused multi-strategy shortlist:
    1) Trend Breakouts (Bullish stocks with strong Technical Score >= 65 & rising momentum)
    2) Confirmed Rebounds (ONLY rebounding dip stocks with reversal signals — never falling red knives)
    """
    candidates: list[dict[str, Any]] = []
    seen: set[str] = set(held_set)

    # Strategy A: Strong Trend Breakouts (Bullish Uptrend Leaders)
    latest_score_date = TechnicalScoreSnapshot.objects.order_by("-trading_date").values_list("trading_date", flat=True).first()
    if latest_score_date:
        bullish_scores = list(
            TechnicalScoreSnapshot.objects.filter(
                trading_date=latest_score_date,
                total_score__gte=Decimal("65.0"),
            )
            .select_related("security", "security__sector")
            .order_by("-total_score")[:20]
        )
        bull_syms = [s.security.symbol for s in bullish_scores if s.security.symbol not in seen]
        ltp_map = _get_latest_ltp_map(bull_syms)
        rsi_map = _get_latest_rsi_map(bull_syms)

        for sc in bullish_scores:
            sym = sc.security.symbol
            if sym in seen:
                continue
            ltp = ltp_map.get(sym)
            if not ltp or ltp <= 0:
                continue
            rsi = rsi_map.get(sym)
            if rsi is not None and rsi >= 72.0:
                continue  # Don't chase overbought tops
            ltp_f = float(ltp)
            score_f = float(sc.total_score)
            candidates.append(
                {
                    "symbol": sym,
                    "company_name": sc.security.company_name,
                    "sector": sc.security.sector.display_name if sc.security.sector else "Other",
                    "ltp": round(ltp_f, 2),
                    "rebound_score": round(score_f, 1),
                    "stage": "trend_breakout",
                    "strategy": "Trend Breakout",
                    "rsi_14": round(rsi, 2) if rsi is not None else None,
                    "support_zone_low": round(ltp_f * 0.94, 2),
                    "bounce_target": round(ltp_f * 1.18, 2),
                    "upside_to_52w_high_pct": 18.0,
                    "risk_reward_ratio": 3.0,
                    "has_bullish_divergence": False,
                    "broker_accumulating": False,
                    "eps": None,
                    "signals": [f"Trend Breakout ({sc.classification})", f"Tech Score {score_f:.0f}/100"]
                    + list(sc.bullish_signals or [])[:2],
                }
            )
            seen.add(sym)
            if len(candidates) >= limit // 2:
                break

    # Strategy B: Confirmed Rebounds ONLY (active bounce / divergence / broker accumulation)
    radar = compute_rebound_radar(stage_filter="rebounding", min_score=60, min_volume=1500, limit=20)
    for c in radar["results"]:
        sym = c["symbol"]
        if sym in seen:
            continue
        if c["eps"] is not None and c["eps"] < 0:
            continue
        c_copy = dict(c)
        c_copy["strategy"] = "Confirmed Rebound"
        candidates.append(c_copy)
        seen.add(sym)
        if len(candidates) >= limit:
            break

    # Interleave Trend Breakouts and Confirmed Rebounds so portfolio stays balanced
    trends = [c for c in candidates if c.get("strategy") == "Trend Breakout"]
    rebounds = [c for c in candidates if c.get("strategy") != "Trend Breakout"]
    interleaved: list[dict[str, Any]] = []
    for i in range(max(len(trends), len(rebounds))):
        if i < len(trends):
            interleaved.append(trends[i])
        if i < len(rebounds):
            interleaved.append(rebounds[i])
    return interleaved[:limit]


def is_ai_fund_llm_configured() -> bool:
    from decouple import config

    return bool((os.environ.get("AI_FUND_API_KEY") or config("AI_FUND_API_KEY", default="")).strip())


def _ask_llm_advisor(
    holdings_summary: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
    slots_available: int,
) -> tuple[list[dict[str, Any]], int]:
    """Optional 1-shot compact LLM review using dedicated AI_FUND_API_KEY.

    Returns (decisions, tokens_used). Falls back cleanly to ([], 0) on any error.
    """
    from decouple import config

    api_key = (os.environ.get("AI_FUND_API_KEY") or config("AI_FUND_API_KEY", default="")).strip()
    if not api_key or not candidates or slots_available <= 0:
        return [], 0

    base_url = (os.environ.get("AI_FUND_BASE_URL") or config("AI_FUND_BASE_URL", default="https://omni.nurseicon.com.np/v1")).rstrip("/")
    model = (os.environ.get("AI_FUND_MODEL") or config("AI_FUND_MODEL", default="auto/best-fast")).strip()

    compact_cands = [
        {
            "sym": c["symbol"],
            "strategy": c.get("strategy", "Rebound"),
            "ltp": c["ltp"],
            "score": c["rebound_score"],
            "rsi": c["rsi_14"],
            "upside_pct": c["upside_to_52w_high_pct"],
            "rr": c["risk_reward_ratio"],
            "signals": c["signals"][:3],
            "news": c.get("news_summary", "no_recent_news"),
        }
        for c in candidates[:6]
    ]

    prompt = (
        "You are a disciplined NEPSE portfolio manager combining Trend Breakouts, Confirmed Rebounds, "
        "and cross-verified multi-source Nepal financial news. Avoid fake/unverified rumors. "
        f"Select up to {min(2, slots_available)} strongest BUY picks from candidates (or empty list if weak). "
        "Return strict JSON: {\"buys\": [{\"sym\": \"...\", \"reason\": \"short 1-line rationale\"}]}.\n"
        f"Current holdings: {json.dumps(holdings_summary)}\n"
        f"Candidates: {json.dumps(compact_cands)}"
    )

    try:
        res = requests.post(
            f"{base_url}/chat/completions",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={
                "model": model,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0.2,
                "max_tokens": 900,
            },
            timeout=15,
        )
        if res.status_code != 200:
            logger.warning("AI Fund LLM call failed (%s): %s", res.status_code, res.text[:200])
            return [], 0
        body = res.json()
        tokens = int(body.get("usage", {}).get("total_tokens", 0))
        msg = body["choices"][0]["message"]
        content = (msg.get("content") or msg.get("reasoning_content") or "").strip()
        import re

        match = re.search(r"\{[\s\S]*\}", content)
        if not match:
            logger.warning("AI Fund LLM returned non-JSON content: %s", content[:200])
            return [], tokens
        parsed = json.loads(match.group(0))
        buys = parsed.get("buys", [])
        if isinstance(buys, list):
            return buys[:slots_available], tokens
    except Exception as exc:
        logger.warning("AI Fund LLM fallback to Quant Engine: %s", exc)
    return [], 0


@transaction.atomic
def run_ai_fund_cycle(trigger: str = "manual") -> dict[str, Any]:
    """Execute one autonomous AI portfolio review cycle (exits -> entries -> log)."""
    fund = AiFundAccount.objects.select_for_update().get(pk=get_or_create_ai_fund().pk)

    # Scheduled runs only execute on active NEPSE trading days (Sun-Thu) when today's prices exist
    if trigger == "scheduled":
        now_local = timezone.localtime(timezone.now())
        # Python weekday: Mon=0..Thu=3, Fri=4, Sat=5, Sun=6 -> NEPSE open Sun(6), Mon(0)-Thu(3)
        if now_local.weekday() in (4, 5):
            return {"skipped": True, "reason": "NEPSE market closed (Fri/Sat)"}
        latest_price_date = DailyPrice.objects.order_by("-trading_date").values_list("trading_date", flat=True).first()
        if latest_price_date != now_local.date():
            return {
                "skipped": True,
                "reason": f"Market holiday or prices not yet synced for {now_local.date()} (latest: {latest_price_date})",
            }

    positions = list(fund.positions.all())
    held_symbols = [p.symbol for p in positions]
    ltp_map = _get_latest_ltp_map(held_symbols)
    rsi_map = _get_latest_rsi_map(held_symbols)

    sells_count = 0
    buys_count = 0
    actions_log: list[str] = []
    tokens_used = 0
    decision_source = "quant"

    stop_loss = float(fund.stop_loss_pct)
    take_profit = float(fund.take_profit_pct)
    trailing_stop = float(fund.trailing_stop_pct)

    # 1. Evaluate Exits on Open Positions
    for pos in positions:
        ltp = ltp_map.get(pos.symbol)
        if not ltp or ltp <= 0:
            continue

        if ltp > pos.highest_price:
            pos.highest_price = _q4(ltp)
            pos.save(update_fields=["highest_price", "updated_at"])

        avg_buy = pos.avg_buy_price
        gain_pct = float(((ltp - avg_buy) / avg_buy) * Decimal("100"))
        peak_gain_pct = float(((pos.highest_price - avg_buy) / avg_buy) * Decimal("100"))
        pullback_from_peak = float(((pos.highest_price - ltp) / pos.highest_price) * Decimal("100"))
        rsi = rsi_map.get(pos.symbol)

        exit_reason: str | None = None
        if gain_pct <= -stop_loss:
            exit_reason = f"Stop-Loss hit ({gain_pct:.1f}% <= -{stop_loss:.0f}%)"
        elif gain_pct >= take_profit:
            exit_reason = f"Take-Profit hit (+{gain_pct:.1f}% >= +{take_profit:.0f}%)"
        elif peak_gain_pct >= 10.0 and pullback_from_peak >= trailing_stop:
            exit_reason = f"Trailing Profit Lock (Peak +{peak_gain_pct:.1f}%, pulled back -{pullback_from_peak:.1f}%)"
        elif gain_pct >= 8.0 and rsi is not None and rsi >= 70.0:
            exit_reason = f"Overbought Reversal Exit (+{gain_pct:.1f}%, RSI {rsi:.1f})"

        if exit_reason:
            bd = calculate_sell_breakdown(pos.quantity, ltp, avg_buy, is_long_term=False)
            net_proceeds = bd["gross_amount"] - bd["total_fees"]
            cost_basis = _q2(Decimal(pos.quantity) * avg_buy)
            realized = _q2(net_proceeds - cost_basis)

            fund.cash_balance = _q2(fund.cash_balance + net_proceeds)
            fund.realized_pnl = _q2(fund.realized_pnl + realized)
            fund.total_fees_paid = _q2(fund.total_fees_paid + bd["total_fees"])

            AiFundTrade.objects.create(
                fund=fund,
                symbol=pos.symbol,
                side=PaperOrder.Side.SELL,
                quantity=pos.quantity,
                price=_q4(ltp),
                gross_amount=bd["gross_amount"],
                total_fees=bd["total_fees"],
                net_amount=net_proceeds,
                realized_pnl=realized,
                decision_source="quant",
                rationale=exit_reason,
            )
            pos.delete()
            sells_count += 1
            actions_log.append(f"SELL {pos.symbol} ({pos.quantity} @ Rs.{ltp:.2f}): {exit_reason}")

    # Refresh remaining positions & equity
    remaining_positions = list(fund.positions.all())
    held_set = {p.symbol for p in remaining_positions}
    holdings_market_val = sum(
        (Decimal(p.quantity) * ltp_map.get(p.symbol, p.avg_buy_price) for p in remaining_positions),
        Decimal("0.00"),
    )
    total_equity = _q2(fund.cash_balance + holdings_market_val)

    # 2. Evaluate Entries (up to 2 new positions per cycle — balanced Trend Breakout + Confirmed Rebound + Verified News)
    slots_available = max(0, fund.max_positions - len(remaining_positions))
    if slots_available > 0 and fund.cash_balance >= MIN_ORDER_CASH:
        raw_eligible = _build_balanced_candidates(held_set, limit=8)
        eligible = []
        from apps.paper_trading.news_verifier import verify_stock_news

        for cand in raw_eligible:
            nv = verify_stock_news(cand["symbol"], cand.get("company_name", ""))
            if nv.get("block_buy"):
                actions_log.append(
                    f"SKIP {cand['symbol']}: Blocked by verified negative news across {nv['sources_count']} sources ({', '.join(nv['trusted_sources'][:2])})"
                )
                continue
            cand["news_summary"] = (
                f"{nv['verification']}:{nv['sentiment']} ({nv['sources_count']} sources)"
                + (f" — {nv['headlines'][0]['title'][:80]}" if nv.get("headlines") else "")
            )
            eligible.append(cand)

        selected_picks: list[tuple[dict[str, Any], str, str]] = []  # (candidate, reason, source)

        if fund.use_llm and is_ai_fund_llm_configured() and eligible:
            holdings_brief = [{"sym": p.symbol, "qty": p.quantity, "avg": float(p.avg_buy_price)} for p in remaining_positions]
            llm_buys, tokens_used = _ask_llm_advisor(holdings_brief, eligible, min(2, slots_available))
            if llm_buys:
                decision_source = "llm"
                cand_by_sym = {c["symbol"]: c for c in eligible}
                for item in llm_buys:
                    sym = str(item.get("sym", "")).upper()
                    if sym in cand_by_sym:
                        selected_picks.append(
                            (cand_by_sym[sym], str(item.get("reason") or "LLM Value-Dip Selection"), "llm")
                        )

        # Quant Engine selection (0 tokens) if LLM not enabled or returned nothing
        if not selected_picks and eligible:
            for c in eligible[: min(2, slots_available)]:
                sigs = ", ".join(c["signals"][:3])
                reason = f"Rebound Score {c['rebound_score']:.0f} · +{c['upside_to_52w_high_pct']:.0f}% to 52W High ({sigs})"
                selected_picks.append((c, reason, "quant"))

        # Execute BUY orders (10-share NEPSE kitta multiples, ~16% equity per slot)
        target_alloc = _q2(total_equity / Decimal(max(fund.max_positions, 1)))
        for cand, reason, src in selected_picks:
            price = Decimal(str(cand["ltp"]))
            budget = min(target_alloc, fund.cash_balance * Decimal("0.97"))
            raw_qty = int(budget // (price * Decimal("1.006")))
            qty = (raw_qty // 10) * 10  # NEPSE 10-kitta lot
            if qty < 10:
                continue

            bd = calculate_buy_breakdown(qty, price)
            if bd["net_amount"] > fund.cash_balance:
                qty = max(10, qty - 10)
                bd = calculate_buy_breakdown(qty, price)
                if bd["net_amount"] > fund.cash_balance:
                    continue

            fund.cash_balance = _q2(fund.cash_balance - bd["net_amount"])
            fund.total_fees_paid = _q2(fund.total_fees_paid + bd["total_fees"])

            AiFundPosition.objects.create(
                fund=fund,
                symbol=cand["symbol"],
                quantity=qty,
                avg_buy_price=_q4(price),
                highest_price=_q4(price),
                entry_reason=reason,
            )
            AiFundTrade.objects.create(
                fund=fund,
                symbol=cand["symbol"],
                side=PaperOrder.Side.BUY,
                quantity=qty,
                price=_q4(price),
                gross_amount=bd["gross_amount"],
                total_fees=bd["total_fees"],
                net_amount=bd["net_amount"],
                realized_pnl=None,
                decision_source=src,
                rationale=reason,
            )
            buys_count += 1
            actions_log.append(f"BUY {cand['symbol']} ({qty} @ Rs.{price:.2f}): {reason}")

    # Recompute final equity after trades
    final_positions = list(fund.positions.all())
    final_ltp = _get_latest_ltp_map([p.symbol for p in final_positions])
    final_mkt_val = sum(
        (Decimal(p.quantity) * final_ltp.get(p.symbol, p.avg_buy_price) for p in final_positions),
        Decimal("0.00"),
    )
    final_equity = _q2(fund.cash_balance + final_mkt_val)

    summary_text = (
        "; ".join(actions_log)
        if actions_log
        else f"Hold — {len(final_positions)}/{fund.max_positions} positions monitored, no exit/entry trigger met."
    )

    fund.last_run_at = timezone.now()
    fund.last_summary = summary_text
    fund.save()

    AiFundRunLog.objects.create(
        fund=fund,
        trigger=trigger,
        decision_source=decision_source,
        buys_count=buys_count,
        sells_count=sells_count,
        equity_value=final_equity,
        cash_balance=fund.cash_balance,
        tokens_used=tokens_used,
        summary=summary_text,
    )

    return {
        "trigger": trigger,
        "decision_source": decision_source,
        "buys": buys_count,
        "sells": sells_count,
        "tokens_used": tokens_used,
        "equity_value": float(final_equity),
        "cash_balance": float(fund.cash_balance),
        "summary": summary_text,
    }


def get_ai_fund_snapshot() -> dict[str, Any]:
    """Serialize the complete AI Fund state for the frontend dashboard."""
    fund = get_or_create_ai_fund()
    positions = list(fund.positions.all())
    ltp_map = _get_latest_ltp_map([p.symbol for p in positions])

    pos_rows = []
    holdings_value = Decimal("0.00")
    cost_basis_total = Decimal("0.00")

    for p in positions:
        ltp = ltp_map.get(p.symbol, p.avg_buy_price)
        mkt_val = _q2(Decimal(p.quantity) * ltp)
        cost = _q2(Decimal(p.quantity) * p.avg_buy_price)
        unr_pnl = _q2(mkt_val - cost)
        unr_pct = float((unr_pnl / cost) * Decimal("100")) if cost > 0 else 0.0
        holdings_value += mkt_val
        cost_basis_total += cost
        pos_rows.append(
            {
                "id": p.id,
                "symbol": p.symbol,
                "quantity": p.quantity,
                "avg_buy_price": float(p.avg_buy_price),
                "current_price": float(ltp),
                "highest_price": float(p.highest_price),
                "market_value": float(mkt_val),
                "unrealized_pnl": float(unr_pnl),
                "unrealized_pnl_pct": round(unr_pct, 2),
                "entry_reason": p.entry_reason,
                "bought_at": p.bought_at.isoformat(),
            }
        )

    total_equity = _q2(fund.cash_balance + holdings_value)
    total_pnl = _q2(total_equity - fund.initial_cash)
    total_return_pct = float((total_pnl / fund.initial_cash) * Decimal("100")) if fund.initial_cash > 0 else 0.0

    trades = [
        {
            "id": t.id,
            "symbol": t.symbol,
            "side": t.side,
            "quantity": t.quantity,
            "price": float(t.price),
            "gross_amount": float(t.gross_amount),
            "total_fees": float(t.total_fees),
            "net_amount": float(t.net_amount),
            "realized_pnl": float(t.realized_pnl) if t.realized_pnl is not None else None,
            "decision_source": t.decision_source,
            "rationale": t.rationale,
            "executed_at": t.executed_at.isoformat(),
        }
        for t in fund.trades.all()[:40]
    ]

    closed_sells = [t for t in fund.trades.filter(side=PaperOrder.Side.SELL) if t.realized_pnl is not None]
    wins = sum(1 for t in closed_sells if t.realized_pnl > 0)
    win_rate = round((wins / len(closed_sells)) * 100.0, 1) if closed_sells else None

    run_logs = [
        {
            "id": r.id,
            "trigger": r.trigger,
            "decision_source": r.decision_source,
            "buys_count": r.buys_count,
            "sells_count": r.sells_count,
            "equity_value": float(r.equity_value),
            "cash_balance": float(r.cash_balance),
            "tokens_used": r.tokens_used,
            "summary": r.summary,
            "created_at": r.created_at.isoformat(),
        }
        for r in fund.run_logs.all()[:20]
    ]

    # Build live AI Watchlist (Redis-cached 180s for instant /ai-fund loads)
    held_symbols_set = {p.symbol for p in positions}
    wl_cache_key = f"ai_fund_watchlist_v1:{','.join(sorted(held_symbols_set))}"
    watchlist_rows = cache.get(wl_cache_key)
    if watchlist_rows is None:
        watchlist_rows = _build_balanced_candidates(held_symbols_set, limit=10)
        cache.set(wl_cache_key, watchlist_rows, timeout=180)

    return {
        "account": {
            "name": fund.name,
            "is_enabled": fund.is_enabled,
            "use_llm": fund.use_llm,
            "llm_key_configured": is_ai_fund_llm_configured(),
            "initial_cash": float(fund.initial_cash),
            "cash_balance": float(fund.cash_balance),
            "holdings_value": float(holdings_value),
            "total_equity": float(total_equity),
            "total_pnl": float(total_pnl),
            "total_return_pct": round(total_return_pct, 2),
            "realized_pnl": float(fund.realized_pnl),
            "total_fees_paid": float(fund.total_fees_paid),
            "win_rate_pct": win_rate,
            "closed_trades": len(closed_sells),
            "max_positions": fund.max_positions,
            "stop_loss_pct": float(fund.stop_loss_pct),
            "take_profit_pct": float(fund.take_profit_pct),
            "trailing_stop_pct": float(fund.trailing_stop_pct),
            "schedule": "Sun–Thu 15:40 NPT (only when NEPSE is open & synced)",
            "last_run_at": fund.last_run_at.isoformat() if fund.last_run_at else None,
            "last_summary": fund.last_summary,
        },
        "positions": pos_rows,
        "watchlist": watchlist_rows,
        "trades": trades,
        "run_logs": run_logs,
    }
