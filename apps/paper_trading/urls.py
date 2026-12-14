"""URL routes for Paper Trading."""

from django.urls import path

from apps.paper_trading.views import (
    PaperAccountResetView,
    PaperOrderCancelView,
    PaperOrderCreateView,
    PaperSummaryView,
)

urlpatterns = [
    path("summary/", PaperSummaryView.as_view(), name="paper-trading-summary"),
    path("orders/", PaperOrderCreateView.as_view(), name="paper-trading-order-create"),
    path("orders/<int:pk>/cancel/", PaperOrderCancelView.as_view(), name="paper-trading-order-cancel"),
    path("reset/", PaperAccountResetView.as_view(), name="paper-trading-reset"),
]
