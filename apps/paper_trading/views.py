"""Paper Trading REST API views."""

from decimal import Decimal

from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.paper_trading.models import PaperOrder
from apps.paper_trading.serializers import (
    PaperAccountSerializer,
    PaperOrderSerializer,
    PaperTradeSerializer,
    PlacePaperOrderSerializer,
    ResetPaperAccountSerializer,
)
from apps.paper_trading.services import (
    PaperTradingError,
    cancel_order,
    get_latest_prices_map,
    get_or_create_account,
    place_order,
    process_pending_limit_orders,
    reset_account,
)


class PaperSummaryView(APIView):
    """GET /api/v1/paper-trading/summary/ — Full virtual trading dashboard payload."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        # Opportunistically evaluate pending limit orders on dashboard refresh
        process_pending_limit_orders()

        account = get_or_create_account(request.user)
        positions = list(account.positions.all())
        pending_orders = list(account.orders.filter(status=PaperOrder.Status.PENDING)[:50])
        recent_orders = list(account.orders.all()[:50])
        recent_trades = list(account.trades.all()[:100])

        symbols = list({p.symbol for p in positions} | {o.symbol for o in pending_orders})
        ltp_map = get_latest_prices_map(symbols)

        invested_value = Decimal("0.00")
        holdings_value = Decimal("0.00")
        enriched_positions = []

        for pos in positions:
            ltp = ltp_map.get(pos.symbol.upper(), pos.avg_buy_price)
            cost = Decimal(pos.quantity) * pos.avg_buy_price
            mkt_val = Decimal(pos.quantity) * ltp
            unrealized = mkt_val - cost
            unrealized_pct = (unrealized / cost * Decimal("100")) if cost > 0 else Decimal("0")
            invested_value += cost
            holdings_value += mkt_val
            enriched_positions.append(
                {
                    "id": pos.id,
                    "symbol": pos.symbol,
                    "quantity": pos.quantity,
                    "avg_buy_price": float(pos.avg_buy_price),
                    "ltp": float(ltp),
                    "invested_value": round(float(cost), 2),
                    "current_value": round(float(mkt_val), 2),
                    "unrealized_pnl": round(float(unrealized), 2),
                    "unrealized_pnl_pct": round(float(unrealized_pct), 2),
                    "first_bought_at": pos.first_bought_at.isoformat(),
                }
            )

        unrealized_pnl = holdings_value - invested_value
        total_equity = account.cash_balance + holdings_value
        total_return = total_equity - account.initial_cash
        total_return_pct = (
            (total_return / account.initial_cash * Decimal("100"))
            if account.initial_cash > 0
            else Decimal("0")
        )

        sell_trades = [t for t in recent_trades if t.side == PaperOrder.Side.SELL]
        winning_sells = sum(1 for t in sell_trades if t.realized_pnl > 0)
        win_rate = round((winning_sells / len(sell_trades)) * 100, 1) if sell_trades else 0.0

        return Response(
            {
                "account": PaperAccountSerializer(account).data,
                "metrics": {
                    "cash_balance": round(float(account.cash_balance), 2),
                    "invested_value": round(float(invested_value), 2),
                    "holdings_value": round(float(holdings_value), 2),
                    "total_equity": round(float(total_equity), 2),
                    "unrealized_pnl": round(float(unrealized_pnl), 2),
                    "realized_pnl": round(float(account.realized_pnl), 2),
                    "total_return": round(float(total_return), 2),
                    "total_return_pct": round(float(total_return_pct), 2),
                    "total_fees_paid": round(float(account.total_fees_paid), 2),
                    "win_rate": win_rate,
                    "total_trades": len(recent_trades),
                    "open_positions_count": len(enriched_positions),
                    "pending_orders_count": len(pending_orders),
                },
                "positions": enriched_positions,
                "pending_orders": PaperOrderSerializer(pending_orders, many=True).data,
                "orders": PaperOrderSerializer(recent_orders, many=True).data,
                "trades": PaperTradeSerializer(recent_trades, many=True).data,
            }
        )


class PaperOrderCreateView(APIView):
    """POST /api/v1/paper-trading/orders/ — Place a Market or Limit BUY/SELL order."""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = PlacePaperOrderSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        try:
            order, trade = place_order(
                user=request.user,
                symbol=data["symbol"],
                side=data["side"],
                order_type=data["order_type"],
                quantity=data["quantity"],
                limit_price=data.get("limit_price"),
                notes=data.get("notes", ""),
            )
        except PaperTradingError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {
                "order": PaperOrderSerializer(order).data,
                "trade": PaperTradeSerializer(trade).data if trade else None,
            },
            status=status.HTTP_201_CREATED,
        )


class PaperOrderCancelView(APIView):
    """POST /api/v1/paper-trading/orders/<pk>/cancel/ — Cancel a pending Limit order."""

    permission_classes = [IsAuthenticated]

    def post(self, request, pk: int):
        try:
            order = cancel_order(request.user, pk)
        except PaperTradingError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"order": PaperOrderSerializer(order).data})


class PaperAccountResetView(APIView):
    """POST /api/v1/paper-trading/reset/ — Reset virtual cash & clear positions/history."""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = ResetPaperAccountSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        account = reset_account(request.user, starting_cash=serializer.validated_data["starting_cash"])
        return Response({"account": PaperAccountSerializer(account).data})
