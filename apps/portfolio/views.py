"""Portfolio API views.

All endpoints require authentication. Users can only access and mutate their own holdings.
"""

from datetime import timedelta
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import QuerySet
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import generics, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.corporate_actions.models import Dividend
from apps.portfolio.fees import calculate_sell_metrics, round2
from apps.portfolio.models import PortfolioHolding, PortfolioTransaction
from apps.portfolio.serializers import (
    PortfolioBulkImportSerializer,
    PortfolioCorporateActionInputSerializer,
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
        sell_txs = [t for t in txs if t.transaction_type == PortfolioTransaction.TransactionType.SELL]
        total_realized_pnl = round2(sum((t.realized_pnl for t in sell_txs), Decimal("0.00")))
        total_proceeds = round2(sum((t.net_receivable for t in sell_txs), Decimal("0.00")))
        total_cost_basis = round2(sum((t.cost_basis for t in sell_txs), Decimal("0.00")))
        total_fees_and_tax = round2(sum((t.total_fees for t in sell_txs), Decimal("0.00")))
        total_cgt = round2(sum((t.cgt for t in sell_txs), Decimal("0.00")))
        winning_trades = sum(1 for t in sell_txs if t.realized_pnl > 0)
        losing_trades = sum(1 for t in sell_txs if t.realized_pnl < 0)

        return Response(
            {
                "transactions": PortfolioTransactionSerializer(txs, many=True).data,
                "summary": {
                    "total_realized_pnl": float(total_realized_pnl),
                    "total_proceeds": float(total_proceeds),
                    "total_cost_basis": float(total_cost_basis),
                    "total_fees_and_tax": float(total_fees_and_tax),
                    "total_cgt": float(total_cgt),
                    "trade_count": len(sell_txs),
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


class PortfolioPendingBonusesView(APIView):
    """Detect pending bonus shares for the user's holdings with expected arrival timeline."""

    permission_classes = [IsAuthenticated]

    def get(self, request) -> Response:
        holdings = list(PortfolioHolding.objects.filter(user=request.user))
        if not holdings:
            return Response({"pending_bonuses": []})

        symbols = list({h.symbol.upper() for h in holdings})
        today = timezone.localdate()
        cutoff_date = today - timedelta(days=540)

        credited_keys = set(
            PortfolioTransaction.objects.filter(
                user=request.user,
                transaction_type=PortfolioTransaction.TransactionType.BONUS,
            ).values_list("symbol", "fiscal_year")
        )

        dividends = (
            Dividend.objects.filter(
                security__symbol__in=symbols,
                bonus_shares__gt=0,
            )
            .select_related("security")
            .order_by("-book_close_date", "-fiscal_year")
        )

        by_symbol: dict[str, list[Dividend]] = {}
        for div in dividends:
            ref_date = div.book_close_date or div.agm_date or div.announcement_date
            if ref_date and ref_date < cutoff_date:
                continue
            sym = div.security.symbol.upper()
            by_symbol.setdefault(sym, []).append(div)

        pending_items = []
        seen_pairs: set[tuple[int, str]] = set()

        for holding in holdings:
            sym = holding.symbol.upper()
            for div in by_symbol.get(sym, []):
                fy = (div.fiscal_year or "").strip()
                if (sym, fy) in credited_keys:
                    continue
                if (holding.id, fy) in seen_pairs:
                    continue

                # If user entered a bought_date on or after book_close_date, they are not eligible
                if holding.bought_date and div.book_close_date and holding.bought_date >= div.book_close_date:
                    continue

                bonus_pct = Decimal(str(div.bonus_shares))
                pending_kitta = int(
                    (Decimal(holding.quantity) * bonus_pct / Decimal("100")).to_integral_value(
                        rounding=ROUND_FLOOR
                    )
                )
                if pending_kitta <= 0:
                    continue

                seen_pairs.add((holding.id, fy))

                if div.book_close_date and today < div.book_close_date:
                    stage = "upcoming"
                    stage_label = "Book Close Upcoming"
                elif div.status == Dividend.Status.DISTRIBUTED:
                    stage = "distributing"
                    stage_label = "Distributing to Demat"
                else:
                    stage = "book_closed"
                    stage_label = "Price Adjusted · Awaiting Demat Credit"

                # Estimate Demat arrival: payout_date if known, else ~60 days after AGM or book close
                if div.payout_date:
                    est_arrival = div.payout_date
                    est_note = "Announced payout date"
                elif div.agm_date:
                    est_arrival = div.agm_date + timedelta(days=60)
                    est_note = "Est. ~60 days after AGM (SEBON listing + CDSC credit)"
                elif div.book_close_date:
                    est_arrival = div.book_close_date + timedelta(days=75)
                    est_note = "Est. ~60–75 days after Book Close"
                else:
                    est_arrival = None
                    est_note = "Awaiting Book Close / AGM date"

                days_until = (est_arrival - today).days if est_arrival else None
                new_qty = holding.quantity + pending_kitta
                old_cost = Decimal(holding.quantity) * holding.buy_price
                cdsc_wacc = (
                    (old_cost + Decimal(pending_kitta) * Decimal("100")) / Decimal(new_qty)
                ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                true_wacc = (old_cost / Decimal(new_qty)).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )

                pending_items.append(
                    {
                        "holding_id": holding.id,
                        "symbol": sym,
                        "held_quantity": holding.quantity,
                        "current_wacc": float(holding.buy_price),
                        "fiscal_year": fy,
                        "bonus_percent": float(bonus_pct),
                        "cash_dividend_percent": (
                            float(div.dividend_per_share) if div.dividend_per_share is not None else 0.0
                        ),
                        "pending_kitta": pending_kitta,
                        "new_total_kitta": new_qty,
                        "cdsc_new_wacc": float(cdsc_wacc),
                        "true_cost_new_wacc": float(true_wacc),
                        "book_close_date": div.book_close_date.isoformat() if div.book_close_date else None,
                        "agm_date": div.agm_date.isoformat() if div.agm_date else None,
                        "payout_date": div.payout_date.isoformat() if div.payout_date else None,
                        "estimated_arrival_date": est_arrival.isoformat() if est_arrival else None,
                        "estimated_arrival_note": est_note,
                        "days_until_estimate": days_until,
                        "status": div.status,
                        "stage": stage,
                        "stage_label": stage_label,
                    }
                )

        return Response({"pending_bonuses": pending_items})


class PortfolioApplyCorporateActionView(APIView):
    """Credit bonus or right shares into a holding and adjust WACC."""

    permission_classes = [IsAuthenticated]

    def post(self, request, pk: int) -> Response:
        serializer = PortfolioCorporateActionInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        action_type = data["action_type"]
        bonus_pct = data.get("bonus_percent")
        explicit_kitta = data.get("kitta")
        fiscal_year = (data.get("fiscal_year") or "").strip()
        wacc_mode = data["wacc_mode"]
        credited_date = data.get("credited_date") or timezone.localdate()
        notes = data.get("notes", "") or ""

        with transaction.atomic():
            holding = get_object_or_404(
                PortfolioHolding.objects.select_for_update(),
                pk=pk,
                user=request.user,
            )

            if explicit_kitta is not None:
                added_kitta = int(explicit_kitta)
            else:
                added_kitta = int(
                    (Decimal(holding.quantity) * Decimal(str(bonus_pct)) / Decimal("100")).to_integral_value(
                        rounding=ROUND_FLOOR
                    )
                )

            if added_kitta <= 0:
                return Response(
                    {"detail": "Calculated bonus/right kitta is 0. Enter kitta manually if needed."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            prev_qty = holding.quantity
            prev_wacc = holding.buy_price
            new_qty = prev_qty + added_kitta

            if action_type == "RIGHT":
                per_share_cost = Decimal("100.0000")
            else:
                per_share_cost = (
                    Decimal("100.0000") if wacc_mode == "cdsc_100" else Decimal("0.0000")
                )

            total_cost = (Decimal(prev_qty) * prev_wacc) + (Decimal(added_kitta) * per_share_cost)
            new_wacc = (total_cost / Decimal(new_qty)).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )

            holding.quantity = new_qty
            holding.buy_price = new_wacc
            holding.save(update_fields=["quantity", "buy_price", "updated_at"])

            tx = PortfolioTransaction.objects.create(
                user=request.user,
                holding=holding,
                symbol=holding.symbol,
                transaction_type=action_type,
                quantity=added_kitta,
                buy_price=prev_wacc,
                sell_price=per_share_cost,
                fiscal_year=fiscal_year,
                bonus_percent=bonus_pct,
                sold_date=credited_date,
                is_long_term=holding.is_long_term,
                gross_amount=round2(Decimal(added_kitta) * per_share_cost),
                cost_basis=round2(Decimal(added_kitta) * per_share_cost),
                broker_fee=Decimal("0.00"),
                sebon_fee=Decimal("0.00"),
                dp_charge=Decimal("0.00"),
                cgt=Decimal("0.00"),
                total_fees=Decimal("0.00"),
                net_receivable=Decimal("0.00"),
                realized_pnl=Decimal("0.00"),
                realized_pnl_pct=Decimal("0.00"),
                notes=notes or f"{action_type.title()} credited ({wacc_mode})",
            )

        return Response(
            {
                "transaction": PortfolioTransactionSerializer(tx).data,
                "updated_holding": PortfolioHoldingSerializer(holding).data,
                "previous_quantity": prev_qty,
                "previous_wacc": float(prev_wacc),
            },
            status=status.HTTP_201_CREATED,
        )
