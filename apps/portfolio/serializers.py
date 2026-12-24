"""Serializers for user portfolio holdings."""

from decimal import ROUND_HALF_UP, Decimal

from django.utils import timezone
from rest_framework import serializers

from apps.portfolio.models import PortfolioHolding, PortfolioTransaction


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


class PortfolioSellInputSerializer(serializers.Serializer):
    """Input payload for recording a partial or full sale of a holding."""

    quantity = serializers.IntegerField(min_value=1)
    sell_price = serializers.DecimalField(
        max_digits=14,
        decimal_places=4,
        min_value=Decimal("0.0001"),
        coerce_to_string=False,
    )
    sold_date = serializers.DateField(required=False, allow_null=True)
    is_long_term = serializers.BooleanField(required=False, allow_null=True, default=None)
    notes = serializers.CharField(required=False, allow_blank=True, default="")

    def to_internal_value(self, data):
        if isinstance(data, dict):
            data = dict(data)
            if data.get("sold_date") == "":
                data["sold_date"] = None
            raw_sp = data.get("sell_price")
            if raw_sp is not None and raw_sp != "":
                try:
                    data["sell_price"] = str(
                        Decimal(str(raw_sp)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
                    )
                except Exception:
                    pass
        return super().to_internal_value(data)

    def validate_sold_date(self, value):
        return value or timezone.localdate()


class PortfolioTransactionSerializer(serializers.ModelSerializer):
    """Serializer for recorded portfolio sell transactions & realized P&L."""

    buy_price = serializers.DecimalField(max_digits=14, decimal_places=4, coerce_to_string=False)
    sell_price = serializers.DecimalField(max_digits=14, decimal_places=4, coerce_to_string=False)
    gross_amount = serializers.DecimalField(max_digits=16, decimal_places=2, coerce_to_string=False)
    cost_basis = serializers.DecimalField(max_digits=16, decimal_places=2, coerce_to_string=False)
    broker_fee = serializers.DecimalField(max_digits=12, decimal_places=2, coerce_to_string=False)
    sebon_fee = serializers.DecimalField(max_digits=12, decimal_places=2, coerce_to_string=False)
    dp_charge = serializers.DecimalField(max_digits=10, decimal_places=2, coerce_to_string=False)
    cgt = serializers.DecimalField(max_digits=12, decimal_places=2, coerce_to_string=False)
    total_fees = serializers.DecimalField(max_digits=12, decimal_places=2, coerce_to_string=False)
    net_receivable = serializers.DecimalField(max_digits=16, decimal_places=2, coerce_to_string=False)
    realized_pnl = serializers.DecimalField(max_digits=16, decimal_places=2, coerce_to_string=False)
    realized_pnl_pct = serializers.DecimalField(max_digits=10, decimal_places=2, coerce_to_string=False)
    bonus_percent = serializers.DecimalField(
        max_digits=8, decimal_places=2, required=False, allow_null=True, coerce_to_string=False
    )

    class Meta:
        model = PortfolioTransaction
        fields = [
            "id",
            "holding",
            "symbol",
            "transaction_type",
            "quantity",
            "buy_price",
            "sell_price",
            "fiscal_year",
            "bonus_percent",
            "sold_date",
            "is_long_term",
            "gross_amount",
            "cost_basis",
            "broker_fee",
            "sebon_fee",
            "dp_charge",
            "cgt",
            "total_fees",
            "net_receivable",
            "realized_pnl",
            "realized_pnl_pct",
            "notes",
            "created_at",
        ]
        read_only_fields = fields


class PortfolioCorporateActionInputSerializer(serializers.Serializer):
    """Input payload for crediting a bonus or right share into a holding."""

    action_type = serializers.ChoiceField(
        choices=[("BONUS", "Bonus Share"), ("RIGHT", "Right Share")],
        default="BONUS",
    )
    bonus_percent = serializers.DecimalField(
        max_digits=8,
        decimal_places=2,
        min_value=Decimal("0.01"),
        required=False,
        allow_null=True,
        coerce_to_string=False,
    )
    kitta = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    fiscal_year = serializers.CharField(max_length=20, required=False, allow_blank=True, default="")
    wacc_mode = serializers.ChoiceField(
        choices=[("cdsc_100", "MeroShare CDSC (Rs. 100 par)"), ("true_zero", "True Cost (Rs. 0)")],
        default="cdsc_100",
    )
    credited_date = serializers.DateField(required=False, allow_null=True)
    notes = serializers.CharField(required=False, allow_blank=True, default="")

    def to_internal_value(self, data):
        if isinstance(data, dict):
            data = dict(data)
            if data.get("credited_date") == "":
                data["credited_date"] = None
            if data.get("bonus_percent") == "":
                data["bonus_percent"] = None
            if data.get("kitta") == "":
                data["kitta"] = None
        return super().to_internal_value(data)

    def validate(self, attrs):
        if not attrs.get("kitta") and not attrs.get("bonus_percent"):
            raise serializers.ValidationError("Provide either bonus_percent or kitta.")
        return attrs

    def validate_credited_date(self, value):
        return value or timezone.localdate()
