from django.contrib import admin

from apps.portfolio.models import PortfolioHolding


@admin.register(PortfolioHolding)
class PortfolioHoldingAdmin(admin.ModelAdmin):
    list_display = ("user", "symbol", "quantity", "buy_price", "bought_date", "is_long_term", "updated_at")
    list_filter = ("is_long_term", "symbol")
    search_fields = ("user__username", "user__email", "symbol", "notes")
    readonly_fields = ("created_at", "updated_at")
