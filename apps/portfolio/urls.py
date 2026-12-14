from django.urls import path

from apps.portfolio.views import (
    PortfolioBulkImportView,
    PortfolioHoldingDetailView,
    PortfolioHoldingListCreateView,
)

urlpatterns = [
    path("", PortfolioHoldingListCreateView.as_view(), name="portfolio-list-create"),
    path("bulk/", PortfolioBulkImportView.as_view(), name="portfolio-bulk-import"),
    path("<int:pk>/", PortfolioHoldingDetailView.as_view(), name="portfolio-detail"),
]
