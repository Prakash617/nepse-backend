"""Security API URL patterns."""

from django.urls import path

from apps.securities.views import (
    SecurityBatchQuotesView,
    SecurityDepthView,
    SecurityDetailView,
    SecurityHistoryView,
    SecurityIntradayView,
    SecurityListView,
    SecurityNewsView,
)

urlpatterns = [
    path("", SecurityListView.as_view(), name="security-list"),
    path("quotes/", SecurityBatchQuotesView.as_view(), name="security-batch-quotes"),
    path("<str:symbol>/", SecurityDetailView.as_view(), name="security-detail"),
    path("<str:symbol>/depth/", SecurityDepthView.as_view(), name="security-depth"),
    path("<str:symbol>/history/", SecurityHistoryView.as_view(), name="security-history"),
    path("<str:symbol>/intraday/", SecurityIntradayView.as_view(), name="security-intraday"),
    path("<str:symbol>/news/", SecurityNewsView.as_view(), name="security-news"),
]
