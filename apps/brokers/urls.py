from django.urls import path

from apps.brokers.views import (
    BrokerDetailView,
    BrokerListView,
    BrokerTopSummaryView,
    SecurityBrokerAnalysisView,
)

urlpatterns = [
    path("", BrokerListView.as_view(), name="broker-list"),
    path("top/", BrokerTopSummaryView.as_view(), name="broker-top"),
    path("security/<str:symbol>/", SecurityBrokerAnalysisView.as_view(), name="security-broker-analysis"),
    path("<str:broker_no>/", BrokerDetailView.as_view(), name="broker-detail"),
]
