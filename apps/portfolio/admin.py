from django.contrib import admin

from apps.portfolio.models import PortfolioHolding, PortfolioTransaction


@admin.register(PortfolioHolding)
class PortfolioHoldingAdmin(admin.ModelAdmin):
    list_display = ("user", "symbol", "quantity", "buy_price", "bought_date", "is_long_term", "updated_at")
    list_filter = ("is_long_term", "symbol")
    search_fields = ("user__username", "user__email", "symbol", "notes")
    readonly_fields = ("created_at", "updated_at")


@admin.register(PortfolioTransaction)
class PortfolioTransactionAdmin(admin.ModelAdmin):
    list_display = (
        "user",
        "transaction_type",
        "symbol",
        "quantity",
        "buy_price",
        "sell_price",
        "realized_pnl",
        "sold_date",
    )
    list_filter = ("transaction_type", "is_long_term", "symbol")
    search_fields = ("user__username", "user__email", "symbol", "notes")
    readonly_fields = ("created_at",)
