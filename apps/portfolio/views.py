"""Portfolio API views.

All endpoints require authentication. Users can only access and mutate their own holdings.
"""

from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import QuerySet
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import generics, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.portfolio.fees import calculate_sell_metrics, round2
from apps.portfolio.models import PortfolioHolding, PortfolioTransaction
from apps.portfolio.serializers import (
    PortfolioBulkImportSerializer,
    PortfolioHoldingSerializer,
    PortfolioSellInputSerializer,
    PortfolioTransactionSerializer,
)


def _merge_or_create_holding(user, validated_data: dict, merge: bool) -> tuple[PortfolioHolding, bool]:
    """Create a holding or merge it into an existing lot for the same symbol.

    Returns (holding, merged).
    """
    symbol = validated_data["symbol"].strip().upper()
    qty = int(validated_data["quantity"])
    price = Decimal(str(validated_data["buy_price"])).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    bought_date = validated_data.get("bought_date")
    is_long_term = bool(validated_data.get("is_long_term", False))
    notes = validated_data.get("notes", "") or ""

    if merge:
        existing = (
            PortfolioHolding.objects.filter(user=user, symbol=symbol)
            .order_by("created_at")
            .first()
        )
        if existing:
            total_qty = existing.quantity + qty
            total_cost = (Decimal(existing.quantity) * existing.buy_price) + (Decimal(qty) * price)
            new_wacc = (total_cost / Decimal(total_qty)).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
            existing.quantity = total_qty
            existing.buy_price = new_wacc
            if not existing.bought_date and bought_date:
                existing.bought_date = bought_date
            if notes:
                existing.notes = notes
            existing.save()
            return existing, True

    created = PortfolioHolding.objects.create(
        user=user,
        symbol=symbol,
        quantity=qty,
        buy_price=price,
        bought_date=bought_date,
        is_long_term=is_long_term,
        notes=notes,
    )
    return created, False


class PortfolioHoldingListCreateView(generics.ListCreateAPIView):
    """List authenticated user's portfolio holdings or add a new holding."""

    serializer_class = PortfolioHoldingSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None

    def get_queryset(self) -> QuerySet:
        if getattr(self, "swagger_fake_view", False) or not self.request.user.is_authenticated:
            return PortfolioHolding.objects.none()
        return PortfolioHolding.objects.filter(user=self.request.user)

    def create(self, request, *args, **kwargs) -> Response:
        merge_raw = request.data.get("merge", False) if isinstance(request.data, dict) else False
        merge = str(merge_raw).lower() in ("true", "1", "yes") if not isinstance(merge_raw, bool) else merge_raw

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        with transaction.atomic():
            holding, merged = _merge_or_create_holding(
                request.user, serializer.validated_data, merge=merge
            )

        out = self.get_serializer(holding).data
        return Response(
            {**out, "merged": merged},
            status=status.HTTP_200_OK if merged else status.HTTP_201_CREATED,
        )


class PortfolioHoldingDetailView(generics.RetrieveUpdateDestroyAPIView):
    """Retrieve, update, or delete a single portfolio holding owned by the user."""

    serializer_class = PortfolioHoldingSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self) -> QuerySet:
        if getattr(self, "swagger_fake_view", False) or not self.request.user.is_authenticated:
            return PortfolioHolding.objects.none()
        return PortfolioHolding.objects.filter(user=self.request.user)


class PortfolioBulkImportView(APIView):
    """Bulk import or migrate holdings from CSV / legacy localStorage."""

    permission_classes = [IsAuthenticated]

    def post(self, request) -> Response:
        serializer = PortfolioBulkImportSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        holdings_data = serializer.validated_data["holdings"]
        merge = serializer.validated_data["merge"]

        saved: list[PortfolioHolding] = []
        with transaction.atomic():
            for item in holdings_data:
                holding, _ = _merge_or_create_holding(request.user, item, merge=merge)
                saved.append(holding)

        all_holdings = PortfolioHolding.objects.filter(user=request.user)
        return Response(
            {
                "imported_count": len(saved),
                "holdings": PortfolioHoldingSerializer(all_holdings, many=True).data,
            },
            status=status.HTTP_201_CREATED,
        )


class PortfolioHoldingSellView(APIView):
    """Record a partial or full sale of a portfolio holding with NEPSE fees & CGT."""

    permission_classes = [IsAuthenticated]

    def post(self, request, pk: int) -> Response:
        serializer = PortfolioSellInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        sell_qty = int(data["quantity"])
        sell_price = Decimal(str(data["sell_price"])).quantize(
            Decimal("0.0001"), rounding=ROUND_HALF_UP
        )
        sold_date = data.get("sold_date") or timezone.localdate()
        is_long_term_override = data.get("is_long_term")
        notes = data.get("notes", "") or ""

        with transaction.atomic():
            holding = get_object_or_404(
                PortfolioHolding.objects.select_for_update(),
                pk=pk,
                user=request.user,
            )

            if sell_qty > holding.quantity:
                return Response(
                    {
                        "detail": (
                            f"Cannot sell {sell_qty} kitta — only {holding.quantity} kitta available."
                        )
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            if is_long_term_override is not None:
                is_long_term = bool(is_long_term_override)
            elif holding.is_long_term:
                is_long_term = True
            elif holding.bought_date:
                is_long_term = (sold_date - holding.bought_date).days >= 365
            else:
                is_long_term = False

            calc = calculate_sell_metrics(
                quantity=sell_qty,
                buy_price=holding.buy_price,
                sell_price=sell_price,
                is_long_term=is_long_term,
            )

            full_exit = sell_qty == holding.quantity
            tx = PortfolioTransaction.objects.create(
                user=request.user,
                holding=None if full_exit else holding,
                symbol=holding.symbol,
                transaction_type=PortfolioTransaction.TransactionType.SELL,
                quantity=sell_qty,
                buy_price=holding.buy_price,
                sell_price=sell_price,
                sold_date=sold_date,
                is_long_term=is_long_term,
                gross_amount=calc.gross_amount,
                cost_basis=calc.cost_basis,
                broker_fee=calc.broker_fee,
                sebon_fee=calc.sebon_fee,
                dp_charge=calc.dp_charge,
                cgt=calc.cgt,
                total_fees=calc.total_fees,
                net_receivable=calc.net_receivable,
                realized_pnl=calc.realized_pnl,
                realized_pnl_pct=calc.realized_pnl_pct,
                notes=notes,
            )

            if full_exit:
                holding.delete()
                remaining_data = None
            else:
                holding.quantity -= sell_qty
                holding.save(update_fields=["quantity", "updated_at"])
                remaining_data = PortfolioHoldingSerializer(holding).data

        return Response(
            {
                "transaction": PortfolioTransactionSerializer(tx).data,
                "holding_deleted": full_exit,
                "remaining_holding": remaining_data,
            },
            status=status.HTTP_201_CREATED,
        )


class PortfolioTransactionListView(APIView):
    """List recorded sell transactions and aggregate realized P&L summary."""

    permission_classes = [IsAuthenticated]

    def get(self, request) -> Response:
        qs = PortfolioTransaction.objects.filter(user=request.user)
        symbol = request.query_params.get("symbol")
        if symbol:
            qs = qs.filter(symbol=symbol.strip().upper())

        txs = list(qs)
        total_realized_pnl = round2(sum((t.realized_pnl for t in txs), Decimal("0.00")))
        total_proceeds = round2(sum((t.net_receivable for t in txs), Decimal("0.00")))
        total_cost_basis = round2(sum((t.cost_basis for t in txs), Decimal("0.00")))
        total_fees_and_tax = round2(sum((t.total_fees for t in txs), Decimal("0.00")))
        total_cgt = round2(sum((t.cgt for t in txs), Decimal("0.00")))
        winning_trades = sum(1 for t in txs if t.realized_pnl > 0)
        losing_trades = sum(1 for t in txs if t.realized_pnl < 0)

        return Response(
            {
                "transactions": PortfolioTransactionSerializer(txs, many=True).data,
                "summary": {
                    "total_realized_pnl": float(total_realized_pnl),
                    "total_proceeds": float(total_proceeds),
                    "total_cost_basis": float(total_cost_basis),
                    "total_fees_and_tax": float(total_fees_and_tax),
                    "total_cgt": float(total_cgt),
                    "trade_count": len(txs),
                    "winning_trades": winning_trades,
                    "losing_trades": losing_trades,
                },
            }
        )


class PortfolioTransactionDetailView(generics.DestroyAPIView):
    """Delete a recorded sell transaction owned by the user."""

    serializer_class = PortfolioTransactionSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self) -> QuerySet:
        if getattr(self, "swagger_fake_view", False) or not self.request.user.is_authenticated:
            return PortfolioTransaction.objects.none()
        return PortfolioTransaction.objects.filter(user=self.request.user)
