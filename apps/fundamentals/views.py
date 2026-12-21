"""Fundamentals API views."""

from django.db.models import QuerySet
from django.shortcuts import get_object_or_404
from rest_framework import generics, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.fundamentals.fetcher import sync_security_fundamental_metrics
from apps.fundamentals.models import CompanyProfile, FinancialReport, FundamentalMetrics
from apps.fundamentals.serializers import (
    CompanyProfileSerializer,
    FinancialReportSerializer,
    FundamentalMetricsSerializer,
)
from apps.securities.models import Security


class CompanyProfileListView(generics.ListAPIView):
    queryset = CompanyProfile.objects.select_related("security").all()
    serializer_class = CompanyProfileSerializer

    def get_queryset(self) -> QuerySet:
        qs = super().get_queryset()

        symbol = self.request.query_params.get("security__symbol")
        if symbol:
            qs = qs.filter(security__symbol__iexact=symbol)

        search = self.request.query_params.get("search")
        if search:
            qs = qs.filter(name__icontains=search)

        return qs.order_by("security__symbol")


class CompanyProfileDetailView(generics.RetrieveAPIView):
    queryset = CompanyProfile.objects.select_related("security").all()
    serializer_class = CompanyProfileSerializer
    lookup_field = "nepse_id"
    lookup_url_kwarg = "nepse_id"


class FinancialReportListView(generics.ListAPIView):
    queryset = FinancialReport.objects.select_related("security").all()
    serializer_class = FinancialReportSerializer

    def get_queryset(self) -> QuerySet:
        qs = super().get_queryset()

        symbol = self.request.query_params.get("security__symbol")
        if symbol:
            qs = qs.filter(security__symbol__iexact=symbol)

        fiscal_year = self.request.query_params.get("fiscal_year")
        if fiscal_year:
            qs = qs.filter(fiscal_year=fiscal_year)

        report_type = self.request.query_params.get("report_type")
        if report_type:
            qs = qs.filter(report_type__icontains=report_type)

        return qs.order_by("-fiscal_year", "security__symbol")


class FinancialReportDetailView(generics.RetrieveAPIView):
    queryset = FinancialReport.objects.select_related("security").all()
    serializer_class = FinancialReportSerializer


class FundamentalMetricsListView(generics.ListAPIView):
    queryset = FundamentalMetrics.objects.select_related("security").all()
    serializer_class = FundamentalMetricsSerializer

    def get_queryset(self) -> QuerySet:
        qs = super().get_queryset()
        symbol = self.request.query_params.get("security__symbol")
        if symbol:
            qs = qs.filter(security__symbol__iexact=symbol)
        return qs.order_by("security__symbol")


class FundamentalMetricsDetailView(APIView):
    """Retrieve (and on-demand fetch if missing) fundamental metrics for a stock symbol."""

    def get(self, request, symbol: str) -> Response:
        security = get_object_or_404(Security, symbol__iexact=symbol.strip())
        refresh = request.query_params.get("refresh") in ("1", "true", "yes")

        metrics = FundamentalMetrics.objects.filter(security=security).first()
        if metrics is None or refresh:
            fetched = sync_security_fundamental_metrics(security)
            if fetched is not None:
                metrics = fetched

        if metrics is None:
            return Response(
                {"detail": f"Fundamental metrics not available for {security.symbol}."},
                status=status.HTTP_404_NOT_FOUND,
            )

        return Response(FundamentalMetricsSerializer(metrics).data)
