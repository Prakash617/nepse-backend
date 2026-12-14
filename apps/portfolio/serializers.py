"""Serializers for user portfolio holdings."""

from decimal import ROUND_HALF_UP, Decimal

from rest_framework import serializers

from apps.portfolio.models import PortfolioHolding


class PortfolioHoldingSerializer(serializers.ModelSerializer):
    """Serializer for reading, creating, and updating a PortfolioHolding."""

    buy_price = serializers.DecimalField(
        max_digits=14,
        decimal_places=4,
        min_value=Decimal("0.0001"),
        coerce_to_string=False,
    )
    bought_date = serializers.DateField(required=False, allow_null=True)
    is_long_term = serializers.BooleanField(required=False, default=False)
    notes = serializers.CharField(required=False, allow_blank=True, default="")

    class Meta:
        model = PortfolioHolding
        fields = [
            "id",
            "symbol",
            "quantity",
            "buy_price",
            "bought_date",
            "is_long_term",
            "notes",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def to_internal_value(self, data):
        if isinstance(data, dict):
            data = dict(data)
            # Gracefully accept empty string "" for optional bought_date
            if data.get("bought_date") == "":
                data["bought_date"] = None
            # Quantize high-precision WACC floats (e.g., 1075.5235001) to 4 decimals before DRF decimal validation
            raw_bp = data.get("buy_price")
            if raw_bp is not None and raw_bp != "":
                try:
                    data["buy_price"] = str(
                        Decimal(str(raw_bp)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
                    )
                except Exception:
                    pass
        return super().to_internal_value(data)

    def validate_symbol(self, value: str) -> str:
        cleaned = value.strip().upper()
        if not cleaned:
            raise serializers.ValidationError("Stock symbol cannot be empty.")
        return cleaned

    def validate_buy_price(self, value: Decimal) -> Decimal:
        return value.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


class PortfolioBulkImportSerializer(serializers.Serializer):
    """Payload for bulk importing or migrating portfolio holdings."""

    holdings = PortfolioHoldingSerializer(many=True)
    merge = serializers.BooleanField(required=False, default=False)
