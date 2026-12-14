"""Celery tasks for Paper Trading limit order matching."""

from celery import shared_task

from apps.paper_trading.services import process_pending_limit_orders


@shared_task(name="paper_trading.match_limit_orders")
def match_limit_orders_task() -> dict:
    """Evaluate all pending paper trading limit orders against live NEPSE prices."""
    return process_pending_limit_orders()
