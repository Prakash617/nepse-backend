"""Broker Analysis API views (Redis-cached)."""

from datetime import timedelta
from decimal import Decimal

from django.core.cache import cache
from django.db.models import F, Max, Sum
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.brokers.models import Broker, DailyBrokerSummary
from apps.securities.models import Security


def _cache_ver() -> int:
    return cache.get("brokers_cache_version") or 1


def _parse_days(request: Request, default: int = 1) -> int:
    try:
        d = int(request.query_params.get("days", default))
        return max(1, min(d, 90))
    except (ValueError, TypeError):
        return default


def _get_date_window(days: int):
    latest = DailyBrokerSummary.objects.aggregate(latest=Max("trading_date"))["latest"]
    if latest is None:
        return None, None
    start = latest - timedelta(days=days - 1) if days > 1 else latest
    return start, latest


def _format_broker_row(row: dict) -> dict:
    buy_qty = int(row.get("buy_qty") or 0)
    sell_qty = int(row.get("sell_qty") or 0)
    buy_amt = Decimal(str(row.get("buy_amount") or 0))
    sell_amt = Decimal(str(row.get("sell_amount") or 0))
    match_qty = int(row.get("match_qty") or 0)
    match_amt = Decimal(str(row.get("match_amount") or 0))
    return {
        "broker_no": row["broker__broker_no"],
        "broker_name": row["broker__name"],
        "buy_qty": buy_qty,
        "buy_amount": str(buy_amt.quantize(Decimal("0.01"))),
        "buy_trades": int(row.get("buy_trades") or 0),
        "avg_buy_price": str((buy_amt / buy_qty).quantize(Decimal("0.01"))) if buy_qty > 0 else None,
        "sell_qty": sell_qty,
        "sell_amount": str(sell_amt.quantize(Decimal("0.01"))),
        "sell_trades": int(row.get("sell_trades") or 0),
        "avg_sell_price": str((sell_amt / sell_qty).quantize(Decimal("0.01"))) if sell_qty > 0 else None,
        "net_qty": buy_qty - sell_qty,
        "net_amount": str((buy_amt - sell_amt).quantize(Decimal("0.01"))),
        "total_turnover": str((buy_amt + sell_amt).quantize(Decimal("0.01"))),
        "match_qty": match_qty,
        "match_amount": str(match_amt.quantize(Decimal("0.01"))),
    }


class BrokerTopSummaryView(APIView):
    """Market-wide top buying, selling, turnover, and net accumulating brokers."""

    def get(self, request: Request) -> Response:
        days = _parse_days(request, default=1)
        try:
            limit = max(1, min(int(request.query_params.get("limit", 15)), 100))
        except (ValueError, TypeError):
            limit = 15

        cache_key = f"brokers_top_v{_cache_ver()}_{days}_{limit}"
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached)

        start, latest = _get_date_window(days)
        if latest is None:
            return Response({
                "latest_date": None,
                "start_date": None,
                "days": days,
                "total_brokers": Broker.objects.count(),
                "top_buyers": [],
                "top_sellers": [],
                "top_turnover": [],
                "top_accumulators": [],
            })

        base = (
            DailyBrokerSummary.objects.filter(trading_date__gte=start, trading_date__lte=latest)
            .values("broker__broker_no", "broker__name")
            .annotate(
                buy_qty=Sum("buy_qty"),
                buy_amount=Sum("buy_amount"),
                buy_trades=Sum("buy_trades"),
                sell_qty=Sum("sell_qty"),
                sell_amount=Sum("sell_amount"),
                sell_trades=Sum("sell_trades"),
                match_qty=Sum("match_qty"),
                match_amount=Sum("match_amount"),
            )
            .annotate(
                turnover=F("buy_amount") + F("sell_amount"),
                net_amt=F("buy_amount") - F("sell_amount"),
            )
        )

        payload = {
            "latest_date": latest.isoformat(),
            "start_date": start.isoformat(),
            "days": days,
            "total_brokers": Broker.objects.count(),
            "top_buyers": [_format_broker_row(r) for r in base.order_by("-buy_amount")[:limit]],
            "top_sellers": [_format_broker_row(r) for r in base.order_by("-sell_amount")[:limit]],
            "top_turnover": [_format_broker_row(r) for r in base.order_by("-turnover")[:limit]],
            "top_accumulators": [_format_broker_row(r) for r in base.order_by("-net_amt")[:limit]],
        }
        cache.set(cache_key, payload, timeout=300)
        return Response(payload)


class BrokerListView(APIView):
    """List all brokers with aggregated activity over the selected window."""

    def get(self, request: Request) -> Response:
        days = _parse_days(request, default=1)
        q = (request.query_params.get("search") or "").strip().lower()
        cache_key = f"brokers_list_v{_cache_ver()}_{days}"
        all_rows = cache.get(cache_key)

        if all_rows is None:
            start, latest = _get_date_window(days)
            stats_map: dict[str, dict] = {}
            if latest is not None:
                qs = (
                    DailyBrokerSummary.objects.filter(trading_date__gte=start, trading_date__lte=latest)
                    .values("broker__broker_no", "broker__name")
                    .annotate(
                        buy_qty=Sum("buy_qty"),
                        buy_amount=Sum("buy_amount"),
                        buy_trades=Sum("buy_trades"),
                        sell_qty=Sum("sell_qty"),
                        sell_amount=Sum("sell_amount"),
                        sell_trades=Sum("sell_trades"),
                        match_qty=Sum("match_qty"),
                        match_amount=Sum("match_amount"),
                    )
                )
                for r in qs:
                    stats_map[r["broker__broker_no"]] = _format_broker_row(r)

            all_rows = []
            for b in Broker.objects.all():
                row = stats_map.get(b.broker_no) or {
                    "broker_no": b.broker_no,
                    "broker_name": b.name,
                    "buy_qty": 0,
                    "buy_amount": "0.00",
                    "buy_trades": 0,
                    "avg_buy_price": None,
                    "sell_qty": 0,
                    "sell_amount": "0.00",
                    "sell_trades": 0,
                    "avg_sell_price": None,
                    "net_qty": 0,
                    "net_amount": "0.00",
                    "total_turnover": "0.00",
                    "match_qty": 0,
                    "match_amount": "0.00",
                }
                row["tms_link"] = b.tms_link
                all_rows.append(row)

            all_rows.sort(key=lambda r: Decimal(r["total_turnover"]), reverse=True)
            cache.set(cache_key, all_rows, timeout=300)

        results = (
            [r for r in all_rows if q in r["broker_no"].lower() or q in r["broker_name"].lower()]
            if q
            else all_rows
        )
        start, latest = _get_date_window(days)
        return Response({
            "latest_date": latest.isoformat() if latest else None,
            "start_date": start.isoformat() if start else None,
            "days": days,
            "count": len(results),
            "results": results,
        })


class BrokerDetailView(APIView):
    """Detailed stock-by-stock breakdown for a single broker."""

    def get(self, request: Request, broker_no: str) -> Response:
        days = _parse_days(request, default=1)
        broker = Broker.objects.filter(broker_no=broker_no).first()
        if not broker:
            return Response({"detail": "Broker not found."}, status=404)

        cache_key = f"broker_detail_v{_cache_ver()}_{broker_no}_{days}"
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached)

        start, latest = _get_date_window(days)
        stocks = []
        totals = {"buy_qty": 0, "buy_amount": Decimal("0"), "sell_qty": 0, "sell_amount": Decimal("0"), "match_qty": 0}
        if latest is not None:
            qs = (
                DailyBrokerSummary.objects.filter(
                    broker=broker, trading_date__gte=start, trading_date__lte=latest
                )
                .values("security__symbol", "security__company_name")
                .annotate(
                    buy_qty=Sum("buy_qty"),
                    buy_amount=Sum("buy_amount"),
                    buy_trades=Sum("buy_trades"),
                    sell_qty=Sum("sell_qty"),
                    sell_amount=Sum("sell_amount"),
                    sell_trades=Sum("sell_trades"),
                    match_qty=Sum("match_qty"),
                )
                .annotate(turnover=F("buy_amount") + F("sell_amount"))
                .order_by("-turnover")[:50]
            )
            for r in qs:
                bq = int(r["buy_qty"] or 0)
                sq = int(r["sell_qty"] or 0)
                ba = Decimal(str(r["buy_amount"] or 0))
                sa = Decimal(str(r["sell_amount"] or 0))
                mq = int(r["match_qty"] or 0)
                totals["buy_qty"] += bq
                totals["buy_amount"] += ba
                totals["sell_qty"] += sq
                totals["sell_amount"] += sa
                totals["match_qty"] += mq
                stocks.append({
                    "symbol": r["security__symbol"],
                    "company_name": r["security__company_name"],
                    "buy_qty": bq,
                    "buy_amount": str(ba.quantize(Decimal("0.01"))),
                    "avg_buy_price": str((ba / bq).quantize(Decimal("0.01"))) if bq > 0 else None,
                    "sell_qty": sq,
                    "sell_amount": str(sa.quantize(Decimal("0.01"))),
                    "avg_sell_price": str((sa / sq).quantize(Decimal("0.01"))) if sq > 0 else None,
                    "net_qty": bq - sq,
                    "net_amount": str((ba - sa).quantize(Decimal("0.01"))),
                    "match_qty": mq,
                })

        payload = {
            "broker_no": broker.broker_no,
            "broker_name": broker.name,
            "tms_link": broker.tms_link,
            "latest_date": latest.isoformat() if latest else None,
            "start_date": start.isoformat() if start else None,
            "days": days,
            "summary": {
                "buy_qty": totals["buy_qty"],
                "buy_amount": str(totals["buy_amount"].quantize(Decimal("0.01"))),
                "sell_qty": totals["sell_qty"],
                "sell_amount": str(totals["sell_amount"].quantize(Decimal("0.01"))),
                "net_qty": totals["buy_qty"] - totals["sell_qty"],
                "net_amount": str((totals["buy_amount"] - totals["sell_amount"]).quantize(Decimal("0.01"))),
                "match_qty": totals["match_qty"],
            },
            "top_bought": sorted(stocks, key=lambda s: Decimal(s["buy_amount"]), reverse=True)[:15],
            "top_sold": sorted(stocks, key=lambda s: Decimal(s["sell_amount"]), reverse=True)[:15],
            "stocks": stocks,
        }
        cache.set(cache_key, payload, timeout=300)
        return Response(payload)


class SecurityBrokerAnalysisView(APIView):
    """Per-stock broker analysis: top buying brokers, top selling brokers, and net accumulation."""

    def get(self, request: Request, symbol: str) -> Response:
        days = _parse_days(request, default=1)
        sec = Security.objects.filter(symbol__iexact=symbol).first()
        if not sec:
            return Response({"detail": "Security not found."}, status=404)

        cache_key = f"security_brokers_v{_cache_ver()}_{sec.symbol}_{days}"
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached)

        start, latest = _get_date_window(days)
        if latest is None:
            return Response({
                "symbol": sec.symbol,
                "company_name": sec.company_name,
                "latest_date": None,
                "start_date": None,
                "days": days,
                "top_buyers": [],
                "top_sellers": [],
                "net_accumulators": [],
                "total_buy_qty": 0,
                "total_buy_amount": "0.00",
                "total_match_qty": 0,
            })

        base = (
            DailyBrokerSummary.objects.filter(
                security=sec, trading_date__gte=start, trading_date__lte=latest
            )
            .values("broker__broker_no", "broker__name")
            .annotate(
                buy_qty=Sum("buy_qty"),
                buy_amount=Sum("buy_amount"),
                buy_trades=Sum("buy_trades"),
                sell_qty=Sum("sell_qty"),
                sell_amount=Sum("sell_amount"),
                sell_trades=Sum("sell_trades"),
                match_qty=Sum("match_qty"),
                match_amount=Sum("match_amount"),
            )
            .annotate(net_amt=F("buy_amount") - F("sell_amount"))
        )

        agg_totals = DailyBrokerSummary.objects.filter(
            security=sec, trading_date__gte=start, trading_date__lte=latest
        ).aggregate(
            total_buy_qty=Sum("buy_qty"),
            total_buy_amount=Sum("buy_amount"),
            total_match_qty=Sum("match_qty"),
        )

        payload = {
            "symbol": sec.symbol,
            "company_name": sec.company_name,
            "latest_date": latest.isoformat(),
            "start_date": start.isoformat(),
            "days": days,
            "total_buy_qty": int(agg_totals["total_buy_qty"] or 0),
            "total_buy_amount": str(Decimal(str(agg_totals["total_buy_amount"] or 0)).quantize(Decimal("0.01"))),
            "total_match_qty": int(agg_totals["total_match_qty"] or 0),
            "top_buyers": [_format_broker_row(r) for r in base.filter(buy_qty__gt=0).order_by("-buy_amount")[:10]],
            "top_sellers": [_format_broker_row(r) for r in base.filter(sell_qty__gt=0).order_by("-sell_amount")[:10]],
            "net_accumulators": [_format_broker_row(r) for r in base.order_by("-net_amt")[:10]],
        }
        cache.set(cache_key, payload, timeout=300)
        return Response(payload)
