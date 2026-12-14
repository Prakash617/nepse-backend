"""Portfolio API views.

All endpoints require authentication. Users can only access and mutate their own holdings.
"""

from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import QuerySet
from rest_framework import generics, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.portfolio.models import PortfolioHolding
from apps.portfolio.serializers import (
    PortfolioBulkImportSerializer,
    PortfolioHoldingSerializer,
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
