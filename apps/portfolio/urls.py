from django.urls import path

from apps.portfolio.views import (
    PortfolioApplyCorporateActionView,
    PortfolioBulkImportView,
    PortfolioHoldingDetailView,
    PortfolioHoldingListCreateView,
    PortfolioHoldingSellView,
    PortfolioPendingBonusesView,
    PortfolioTransactionDetailView,
    PortfolioTransactionListView,
)

urlpatterns = [
    path("", PortfolioHoldingListCreateView.as_view(), name="portfolio-list-create"),
    path("bulk/", PortfolioBulkImportView.as_view(), name="portfolio-bulk-import"),
    path("pending-bonuses/", PortfolioPendingBonusesView.as_view(), name="portfolio-pending-bonuses"),
    path("transactions/", PortfolioTransactionListView.as_view(), name="portfolio-transactions"),
    path(
        "transactions/<int:pk>/",
        PortfolioTransactionDetailView.as_view(),
        name="portfolio-transaction-detail",
    ),
    path("<int:pk>/sell/", PortfolioHoldingSellView.as_view(), name="portfolio-sell"),
    path(
        "<int:pk>/apply-corporate-action/",
        PortfolioApplyCorporateActionView.as_view(),
        name="portfolio-apply-corporate-action",
    ),
    path("<int:pk>/", PortfolioHoldingDetailView.as_view(), name="portfolio-detail"),
]
