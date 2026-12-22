"""Celery tasks for Paper Trading limit order matching."""

from celery import shared_task

from apps.paper_trading.services import process_pending_limit_orders


@shared_task(name="paper_trading.match_limit_orders")
def match_limit_orders_task() -> dict:
    """Evaluate all pending paper trading limit orders against live NEPSE prices."""
    return process_pending_limit_orders()


@shared_task(name="paper_trading.run_ai_fund_daily")
def run_ai_fund_daily_task() -> dict:
    """Run the daily autonomous AI Fund portfolio cycle (1x/day after market close)."""
    from apps.paper_trading.ai_fund import get_or_create_ai_fund, run_ai_fund_cycle

    fund = get_or_create_ai_fund()
    if not fund.is_enabled:
        return {"skipped": True, "reason": "AI Fund is paused"}
    return run_ai_fund_cycle(trigger="scheduled")
