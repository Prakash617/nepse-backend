"""Corporate Actions API views."""

from datetime import date, timedelta

from django.db.models import Q, QuerySet
from rest_framework import generics
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.corporate_actions.models import BonusShare, CorporateEvent, Dividend
from apps.corporate_actions.serializers import (
    BonusShareSerializer,
    CorporateEventSerializer,
    DividendSerializer,
)


class DividendListView(generics.ListAPIView):
    queryset = Dividend.objects.select_related("security").all()
    serializer_class = DividendSerializer

    def get_queryset(self) -> QuerySet:
        qs = super().get_queryset()

        symbol = self.request.query_params.get("security__symbol")
        if symbol:
            qs = qs.filter(security__symbol__iexact=symbol)

        fiscal_year = self.request.query_params.get("fiscal_year")
        if fiscal_year:
            qs = qs.filter(fiscal_year=fiscal_year)

        return qs.order_by("-fiscal_year", "-announcement_date", "security__symbol")


class DividendDetailView(generics.RetrieveAPIView):
    queryset = Dividend.objects.select_related("security").all()
    serializer_class = DividendSerializer


class BonusShareListView(generics.ListAPIView):
    queryset = BonusShare.objects.select_related("security").all()
    serializer_class = BonusShareSerializer

    def get_queryset(self) -> QuerySet:
        qs = super().get_queryset()

        symbol = self.request.query_params.get("security__symbol")
        if symbol:
            qs = qs.filter(security__symbol__iexact=symbol)

        fiscal_year = self.request.query_params.get("fiscal_year")
        if fiscal_year:
            qs = qs.filter(fiscal_year=fiscal_year)

        return qs.order_by("-fiscal_year", "security__symbol")


class BonusShareDetailView(generics.RetrieveAPIView):
    queryset = BonusShare.objects.select_related("security").all()
    serializer_class = BonusShareSerializer


class CorporateEventListView(generics.ListAPIView):
    queryset = CorporateEvent.objects.select_related("security").all()
    serializer_class = CorporateEventSerializer

    def get_queryset(self) -> QuerySet:
        qs = super().get_queryset()
        symbol = self.request.query_params.get("security__symbol")
        if symbol:
            qs = qs.filter(security__symbol__iexact=symbol)

        symbols_csv = self.request.query_params.get("symbols")
        if symbols_csv:
            syms = [s.strip().upper() for s in symbols_csv.split(",") if s.strip()]
            if syms:
                qs = qs.filter(security__symbol__in=syms)

        event_type = self.request.query_params.get("event_type")
        if event_type:
            qs = qs.filter(event_type=event_type)

        if self.request.query_params.get("upcoming", "").lower() in ("1", "true", "yes"):
            today = date.today()
            days = int(self.request.query_params.get("days", "60") or 60)
            end = today + timedelta(days=min(max(days, 1), 365))
            qs = qs.filter(
                Q(event_date__gte=today, event_date__lte=end)
                | Q(book_close_date__gte=today, book_close_date__lte=end)
                | Q(close_date__gte=today, close_date__lte=end)
            )

        return qs.order_by("event_date", "-created_at")


class UpcomingCorporateActionsView(APIView):
    """Consolidated upcoming Book Close, AGM, Right Share, Auction, and Lock-in events."""

    def get(self, request):
        today = date.today()
        try:
            days = min(max(int(request.query_params.get("days", "60")), 1), 365)
        except ValueError:
            days = 60
        end = today + timedelta(days=days)

        symbols_csv = request.query_params.get("symbols", "")
        syms = [s.strip().upper() for s in symbols_csv.split(",") if s.strip()]
        event_type = request.query_params.get("event_type", "").strip()

        events_qs = CorporateEvent.objects.select_related("security").filter(
            Q(event_date__gte=today, event_date__lte=end)
            | Q(book_close_date__gte=today, book_close_date__lte=end)
            | Q(close_date__gte=today, close_date__lte=end)
        )
        if syms:
            events_qs = events_qs.filter(security__symbol__in=syms)
        if event_type:
            events_qs = events_qs.filter(event_type=event_type)

        items = list(CorporateEventSerializer(events_qs.order_by("event_date")[:100], many=True).data)

        # Also include Dividends with upcoming book_close_date or agm_date
        if not event_type or event_type in ("book_close", "agm"):
            div_qs = Dividend.objects.select_related("security").filter(
                Q(book_close_date__gte=today, book_close_date__lte=end)
                | Q(agm_date__gte=today, agm_date__lte=end)
            )
            if syms:
                div_qs = div_qs.filter(security__symbol__in=syms)
            for d in div_qs.order_by("book_close_date", "agm_date")[:50]:
                parts = []
                if d.bonus_shares:
                    parts.append(f"{d.bonus_shares}% Bonus")
                if d.dividend_per_share:
                    parts.append(f"{d.dividend_per_share}% Cash")
                ratio = " + ".join(parts) or "Dividend"
                if d.book_close_date and today <= d.book_close_date <= end and (not event_type or event_type == "book_close"):
                    items.append({
                        "id": f"div-bc-{d.id}",
                        "security": d.security_id,
                        "security_symbol": d.security.symbol,
                        "security_name": d.security.company_name,
                        "event_type": "book_close",
                        "event_type_display": "Book Closure",
                        "title": f"{d.security.symbol} Book Close ({ratio})",
                        "fiscal_year": d.fiscal_year,
                        "ratio_or_percent": ratio,
                        "book_close_date": d.book_close_date.isoformat(),
                        "open_date": None,
                        "close_date": None,
                        "event_date": d.book_close_date.isoformat(),
                        "days_remaining": (d.book_close_date - today).days,
                        "units": None,
                        "source_url": "",
                        "notes": f"FY {d.fiscal_year} dividend book closure.",
                    })

        items.sort(key=lambda x: x.get("event_date") or "9999-12-31")
        return Response({"count": len(items), "results": items})
