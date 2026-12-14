"""DRF serializers for Paper Trading."""

from decimal import Decimal

from rest_framework import serializers

from apps.paper_trading.models import PaperAccount, PaperOrder, PaperPosition, PaperTrade


class PaperAccountSerializer(serializers.ModelSerializer):
    initial_cash = serializers.DecimalField(max_digits=16, decimal_places=2, coerce_to_string=False)
    cash_balance = serializers.DecimalField(max_digits=16, decimal_places=2, coerce_to_string=False)
    realized_pnl = serializers.DecimalField(max_digits=16, decimal_places=2, coerce_to_string=False)
    total_fees_paid = serializers.DecimalField(max_digits=16, decimal_places=2, coerce_to_string=False)

    class Meta:
        model = PaperAccount
        fields = [
            "id",
            "initial_cash",
            "cash_balance",
            "realized_pnl",
            "total_fees_paid",
            "created_at",
            "updated_at",
        ]


class PaperPositionSerializer(serializers.ModelSerializer):
    avg_buy_price = serializers.DecimalField(max_digits=14, decimal_places=4, coerce_to_string=False)

    class Meta:
        model = PaperPosition
        fields = [
            "id",
            "symbol",
            "quantity",
            "avg_buy_price",
            "first_bought_at",
            "updated_at",
        ]


class PaperOrderSerializer(serializers.ModelSerializer):
    limit_price = serializers.DecimalField(
        max_digits=14, decimal_places=4, required=False, allow_null=True, coerce_to_string=False
    )
    executed_price = serializers.DecimalField(
        max_digits=14, decimal_places=4, required=False, allow_null=True, coerce_to_string=False
    )

    class Meta:
        model = PaperOrder
        fields = [
            "id",
            "symbol",
            "side",
            "order_type",
            "quantity",
            "limit_price",
            "executed_price",
            "status",
            "notes",
            "created_at",
            "executed_at",
        ]


class PaperTradeSerializer(serializers.ModelSerializer):
    price = serializers.DecimalField(max_digits=14, decimal_places=4, coerce_to_string=False)
    gross_amount = serializers.DecimalField(max_digits=16, decimal_places=2, coerce_to_string=False)
    broker_commission = serializers.DecimalField(max_digits=12, decimal_places=2, coerce_to_string=False)
    sebon_fee = serializers.DecimalField(max_digits=12, decimal_places=2, coerce_to_string=False)
    dp_charge = serializers.DecimalField(max_digits=12, decimal_places=2, coerce_to_string=False)
    cgt = serializers.DecimalField(max_digits=12, decimal_places=2, coerce_to_string=False)
    total_fees = serializers.DecimalField(max_digits=12, decimal_places=2, coerce_to_string=False)
    net_amount = serializers.DecimalField(max_digits=16, decimal_places=2, coerce_to_string=False)
    realized_pnl = serializers.DecimalField(max_digits=16, decimal_places=2, coerce_to_string=False)

    class Meta:
        model = PaperTrade
        fields = [
            "id",
            "order_id",
            "symbol",
            "side",
            "quantity",
            "price",
            "gross_amount",
            "broker_commission",
            "sebon_fee",
            "dp_charge",
            "cgt",
            "total_fees",
            "net_amount",
            "realized_pnl",
            "executed_at",
        ]


class PlacePaperOrderSerializer(serializers.Serializer):
    symbol = serializers.CharField(max_length=20)
    side = serializers.ChoiceField(choices=PaperOrder.Side.choices)
    order_type = serializers.ChoiceField(
        choices=PaperOrder.OrderType.choices,
        default=PaperOrder.OrderType.MARKET,
    )
    quantity = serializers.IntegerField(min_value=1)
    limit_price = serializers.DecimalField(
        max_digits=14,
        decimal_places=4,
        min_value=Decimal("0.01"),
        required=False,
        allow_null=True,
    )
    notes = serializers.CharField(required=False, allow_blank=True, default="")


class ResetPaperAccountSerializer(serializers.Serializer):
    starting_cash = serializers.DecimalField(
        max_digits=16,
        decimal_places=2,
        min_value=Decimal("10000.00"),
        max_value=Decimal("100000000.00"),
        required=False,
        default=Decimal("1000000.00"),
    )
