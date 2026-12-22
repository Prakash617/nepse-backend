"""API views for the standalone Autonomous AI Paper Trading Fund."""

from __future__ import annotations

from decimal import Decimal

from rest_framework import permissions, status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.paper_trading.ai_fund import (
    get_ai_fund_snapshot,
    get_or_create_ai_fund,
    run_ai_fund_cycle,
)
from apps.paper_trading.models import DEFAULT_VIRTUAL_CASH


class AiFundSummaryView(APIView):
    """Read-only view of the autonomous AI Fund portfolio, holdings, trades, and run logs."""

    permission_classes = [permissions.AllowAny]

    def get(self, request: Request) -> Response:
        return Response(get_ai_fund_snapshot(), status=status.HTTP_200_OK)


class AiFundRunNowView(APIView):
    """Trigger one AI Fund portfolio review cycle manually."""

    permission_classes = [permissions.IsAuthenticated]

    def post(self, request: Request) -> Response:
        result = run_ai_fund_cycle(trigger="manual")
        return Response(
            {"run_result": result, "snapshot": get_ai_fund_snapshot()},
            status=status.HTTP_200_OK,
        )


class AiFundConfigView(APIView):
    """Update AI Fund risk parameters and mode (Quant 0-token vs optional separate LLM key)."""

    permission_classes = [permissions.IsAuthenticated]

    def patch(self, request: Request) -> Response:
        fund = get_or_create_ai_fund()
        data = request.data
        if "is_enabled" in data:
            fund.is_enabled = bool(data["is_enabled"])
        if "use_llm" in data:
            fund.use_llm = bool(data["use_llm"])
        if "max_positions" in data:
            fund.max_positions = max(1, min(12, int(data["max_positions"])))
        if "stop_loss_pct" in data:
            fund.stop_loss_pct = Decimal(str(max(3.0, min(30.0, float(data["stop_loss_pct"])))))
        if "take_profit_pct" in data:
            fund.take_profit_pct = Decimal(str(max(5.0, min(80.0, float(data["take_profit_pct"])))))
        if "trailing_stop_pct" in data:
            fund.trailing_stop_pct = Decimal(str(max(2.0, min(20.0, float(data["trailing_stop_pct"])))))
        fund.save()
        return Response(get_ai_fund_snapshot(), status=status.HTTP_200_OK)


class AiFundResetView(APIView):
    """Reset the standalone AI Fund back to Rs. 10,00,000 (does NOT touch user PaperAccount)."""

    permission_classes = [permissions.IsAuthenticated]

    def post(self, request: Request) -> Response:
        fund = get_or_create_ai_fund()
        fund.positions.all().delete()
        fund.trades.all().delete()
        fund.run_logs.all().delete()
        fund.initial_cash = DEFAULT_VIRTUAL_CASH
        fund.cash_balance = DEFAULT_VIRTUAL_CASH
        fund.realized_pnl = Decimal("0.00")
        fund.total_fees_paid = Decimal("0.00")
        fund.last_run_at = None
        fund.last_summary = "Reset to Rs. 10,00,000 fresh virtual capital."
        fund.save()
        return Response(get_ai_fund_snapshot(), status=status.HTTP_200_OK)
