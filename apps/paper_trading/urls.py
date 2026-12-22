"""URL routes for Paper Trading."""

from django.urls import path

from apps.paper_trading.views import (
    PaperAccountResetView,
    PaperOrderCancelView,
    PaperOrderCreateView,
    PaperSummaryView,
)
from apps.paper_trading.views_ai_fund import (
    AiFundConfigView,
    AiFundResetView,
    AiFundRunNowView,
    AiFundSummaryView,
)

urlpatterns = [
    path("summary/", PaperSummaryView.as_view(), name="paper-trading-summary"),
    path("orders/", PaperOrderCreateView.as_view(), name="paper-trading-order-create"),
    path("orders/<int:pk>/cancel/", PaperOrderCancelView.as_view(), name="paper-trading-order-cancel"),
    path("reset/", PaperAccountResetView.as_view(), name="paper-trading-reset"),
    # Standalone Autonomous AI Paper Trading Fund
    path("ai-fund/", AiFundSummaryView.as_view(), name="ai-fund-summary"),
    path("ai-fund/run/", AiFundRunNowView.as_view(), name="ai-fund-run"),
    path("ai-fund/config/", AiFundConfigView.as_view(), name="ai-fund-config"),
    path("ai-fund/reset/", AiFundResetView.as_view(), name="ai-fund-reset"),
]
