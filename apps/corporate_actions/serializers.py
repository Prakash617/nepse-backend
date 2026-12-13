"""Corporate Actions serializers."""

from datetime import date

from rest_framework import serializers

from apps.corporate_actions.models import BonusShare, CorporateEvent, Dividend


class DividendSerializer(serializers.ModelSerializer):
    security_symbol = serializers.CharField(source="security.symbol", read_only=True)
    security_name = serializers.CharField(source="security.company_name", read_only=True)
    days_until_book_close = serializers.SerializerMethodField()

    class Meta:
        model = Dividend
        fields = [
            "id",
            "security",
            "security_symbol",
            "security_name",
            "fiscal_year",
            "dividend_per_share",
            "bonus_shares",
            "announcement_date",
            "book_close_date",
            "agm_date",
            "payout_date",
            "status",
            "days_until_book_close",
            "updated_at",
        ]
        read_only_fields = ["id", "updated_at"]

    def get_days_until_book_close(self, obj: Dividend) -> int | None:
        if not obj.book_close_date:
            return None
        return (obj.book_close_date - date.today()).days


class BonusShareSerializer(serializers.ModelSerializer):
    security_symbol = serializers.CharField(source="security.symbol", read_only=True)

    class Meta:
        model = BonusShare
        fields = [
            "id",
            "security",
            "security_symbol",
            "fiscal_year",
            "bonus_ratio",
            "announcement_date",
            "updated_at",
        ]
        read_only_fields = ["id", "updated_at"]


class CorporateEventSerializer(serializers.ModelSerializer):
    security_symbol = serializers.CharField(source="security.symbol", read_only=True)
    security_name = serializers.CharField(source="security.company_name", read_only=True)
    event_type_display = serializers.CharField(source="get_event_type_display", read_only=True)
    days_remaining = serializers.SerializerMethodField()

    class Meta:
        model = CorporateEvent
        fields = [
            "id",
            "security",
            "security_symbol",
            "security_name",
            "event_type",
            "event_type_display",
            "title",
            "fiscal_year",
            "ratio_or_percent",
            "book_close_date",
            "open_date",
            "close_date",
            "event_date",
            "days_remaining",
            "units",
            "source_url",
            "notes",
            "updated_at",
        ]
        read_only_fields = ["id", "updated_at"]

    def get_days_remaining(self, obj: CorporateEvent) -> int | None:
        target = obj.event_date or obj.book_close_date or obj.close_date or obj.open_date
        if not target:
            return None
        return (target - date.today()).days
