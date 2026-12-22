import logging

from django.core.cache import cache
from django.db.models import Q, QuerySet
from django.utils import timezone
from rest_framework import generics
from rest_framework.exceptions import NotFound
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.caching import CachedListMixin
from apps.prices.models import DailyPrice, IntradayPrice
from apps.prices.serializers import DailyPriceSerializer, IntradayPriceSerializer
from apps.sectors.models import Sector
from apps.securities.models import Security
from apps.securities.serializers import SecurityDetailSerializer, SecurityListSerializer
from integrations.nepse.client import NepseClient

logger = logging.getLogger(__name__)


class SecurityPagination(PageNumberPagination):
    page_size = 20
    page_size_query_param = "page_size"
    max_page_size = 2000


class HistoryPagination(PageNumberPagination):
    page_size = 5000
    page_size_query_param = "page_size"
    max_page_size = 10000


class SecurityListView(generics.ListAPIView):
    serializer_class = SecurityListSerializer
    pagination_class = SecurityPagination

    def get_queryset(self) -> QuerySet:
        qs = Security.objects.select_related("sector").all()

        search = self.request.query_params.get("search")
        if search:
            qs = qs.filter(Q(symbol__icontains=search) | Q(company_name__icontains=search))

        sector = self.request.query_params.get("sector")
        if sector:
            if sector.isdigit():
                qs = qs.filter(sector__nepse_id=int(sector))
            elif Sector.objects.filter(Q(name__iexact=sector) | Q(display_name__iexact=sector)).exists():
                qs = qs.filter(Q(sector__name__iexact=sector) | Q(sector__display_name__iexact=sector))
            else:
                qs = qs.filter(Q(sector__name__icontains=sector) | Q(sector__display_name__icontains=sector))

        security_type = self.request.query_params.get("security_type")
        if security_type:
            qs = qs.filter(security_type__iexact=security_type)

        ordering = self.request.query_params.get("ordering", "symbol")
        allowed_orderings = {"symbol", "company_name", "security_type", "listing_date"}
        if ordering.lstrip("-") in allowed_orderings:
            qs = qs.order_by(ordering)
        else:
            qs = qs.order_by("symbol")

        return qs


class SecurityDetailView(generics.RetrieveAPIView):
    queryset = Security.objects.select_related("sector").all()
    serializer_class = SecurityDetailSerializer
    lookup_field = "symbol"
    lookup_url_kwarg = "symbol"

    def retrieve(self, request, *args, **kwargs):
        symbol = self.kwargs[self.lookup_url_kwarg].strip().upper()
        cache_key = f"security_detail_v1:{symbol}"
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached)
        instance = self.get_object()
        serializer = self.get_serializer(instance)
        cache.set(cache_key, serializer.data, timeout=300)
        return Response(serializer.data)

    def get_object(self) -> Security:
        queryset = self.filter_queryset(self.get_queryset())
        symbol = self.kwargs[self.lookup_url_kwarg]
        obj = queryset.filter(symbol__iexact=symbol).first()
        if obj is None:
            raise NotFound("Security not found.")
        self.check_object_permissions(self.request, obj)
        return obj


class SecurityHistoryView(CachedListMixin, generics.ListAPIView):
    serializer_class = DailyPriceSerializer
    lookup_field = "symbol"
    queryset = DailyPrice.objects.none()
    pagination_class = HistoryPagination
    cache_key_prefix = "security_history"
    cache_timeout = 300
    cache_control_max_age = 60

    def get_queryset(self) -> QuerySet:
        if getattr(self, "swagger_fake_view", False):
            return DailyPrice.objects.none()
        symbol = self.kwargs["symbol"]
        qs = DailyPrice.objects.filter(
            security__symbol__iexact=symbol,
        ).select_related("security")

        start_date = self.request.query_params.get("start")
        if start_date:
            qs = qs.filter(trading_date__gte=start_date)

        end_date = self.request.query_params.get("end")
        if end_date:
            qs = qs.filter(trading_date__lte=end_date)

        qs = qs.order_by("trading_date")
        return qs


class SecurityIntradayView(generics.ListAPIView):
    serializer_class = IntradayPriceSerializer
    lookup_field = "symbol"
    queryset = IntradayPrice.objects.none()
    pagination_class = HistoryPagination

    def get_queryset(self) -> QuerySet:
        if getattr(self, "swagger_fake_view", False):
            return IntradayPrice.objects.none()
        symbol = self.kwargs["symbol"]
        return IntradayPrice.objects.filter(
            security__symbol__iexact=symbol,
        ).select_related("security").order_by("-timestamp")


class SecurityDepthView(APIView):
    """Live NEPSE Level-2 Market Depth (Bid/Ask Order Book) for a security."""

    CACHE_TTL_SECONDS = 15

    def get(self, request, symbol: str) -> Response:
        security = Security.objects.filter(symbol__iexact=symbol).first()
        if security is None:
            raise NotFound("Security not found.")

        cache_key = f"nepse:market_depth:{security.symbol.upper()}"
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached)

        try:
            raw = NepseClient().get_market_depth(security.nepse_id)
        except Exception as exc:
            logger.warning("Failed to fetch NEPSE market depth for %s: %s", security.symbol, exc)
            return Response(
                {
                    "symbol": security.symbol,
                    "security_id": security.nepse_id,
                    "totalBuyQty": 0,
                    "totalSellQty": 0,
                    "buyMarketDepthList": [],
                    "sellMarketDepthList": [],
                    "asOf": timezone.localtime().strftime("%Y-%m-%d %H:%M:%S NPT"),
                    "error": "Live market depth temporarily unavailable from NEPSE.",
                }
            )

        depth_block = raw.get("marketDepth") if isinstance(raw.get("marketDepth"), dict) else raw
        buy_list = depth_block.get("buyMarketDepthList") or []
        sell_list = depth_block.get("sellMarketDepthList") or []

        payload = {
            "symbol": security.symbol,
            "security_id": security.nepse_id,
            "totalBuyQty": int(raw.get("totalBuyQty") or 0),
            "totalSellQty": int(raw.get("totalSellQty") or 0),
            "buyMarketDepthList": buy_list[:5],
            "sellMarketDepthList": sell_list[:5],
            "asOf": timezone.localtime().strftime("%Y-%m-%d %H:%M:%S NPT"),
        }
        cache.set(cache_key, payload, self.CACHE_TTL_SECONDS)
        return Response(payload)

class SecurityBatchQuotesView(APIView):
    """Return latest price quotes for a comma-separated list of symbols in 1 query (cached 60s)."""

    permission_classes = [AllowAny]

    def get(self, request):
        from django.core.cache import cache

        from apps.prices.models import DailyPrice

        raw = (request.query_params.get("symbols") or "").strip()
        symbols = sorted({s.strip().upper() for s in raw.split(",") if s.strip()})
        if not symbols:
            return Response({"quotes": {}})

        cache_key = "batch_quotes:" + ",".join(symbols[:100])
        cached = cache.get(cache_key)
        if cached is not None:
            return Response({"quotes": cached})

        latest_rows = (
            DailyPrice.objects.filter(security__symbol__in=symbols[:100])
            .select_related("security", "security__sector")
            .order_by("security_id", "-trading_date")
            .distinct("security_id")
        )

        quotes = {}
        for row in latest_rows:
            sym = row.security.symbol.upper()
            ltp = float(row.close or row.ltp or 0)
            prev = float(row.previous_close or 0) or ltp
            pct = (
                float(row.percentage_change)
                if row.percentage_change is not None
                else (round(((ltp - prev) / prev) * 100, 2) if prev > 0 else 0.0)
            )
            quotes[sym] = {
                "symbol": sym,
                "ltp": ltp,
                "prevClose": prev,
                "changePct": pct,
                "tradingDate": str(row.trading_date),
                "companyName": row.security.company_name or sym,
                "sector": (
                    row.security.sector.display_name
                    if getattr(row.security, "sector", None)
                    else "Other"
                ),
            }

        cache.set(cache_key, quotes, 60)
        return Response({"quotes": quotes})


class SecurityNewsView(APIView):
    """Return persistent multi-source verified news stored for a stock.

    Auto-fetches & persists fresh multi-source news if none is stored or latest is > 2h old.
    """

    permission_classes = [AllowAny]

    def get(self, request, symbol: str):
        from datetime import timedelta

        from apps.paper_trading.news_verifier import verify_stock_news
        from apps.securities.models import StockNews

        sec = Security.objects.filter(symbol__iexact=symbol.strip()).first()
        if sec is None:
            raise NotFound("Security not found.")

        refresh = (request.query_params.get("refresh") or "").lower() in ("1", "true")
        latest = StockNews.objects.filter(security=sec).order_by("-fetched_at").first()
        is_stale = latest is None or (timezone.now() - latest.fetched_at) > timedelta(hours=2)

        if refresh or is_stale:
            verify_stock_news(sec.symbol, sec.company_name)

        articles = StockNews.objects.filter(security=sec).order_by("-fetched_at", "-id")[:25]
        items = [
            {
                "id": a.id,
                "title": a.title,
                "source": a.source,
                "link": a.url,
                "pubDate": a.published_at,
                "sentiment": a.sentiment,
                "is_trusted": a.is_trusted,
                "verification": a.verification,
                "fetched_at": a.fetched_at.isoformat(),
            }
            for a in articles
        ]
        return Response({"symbol": sec.symbol, "count": len(items), "items": items})
