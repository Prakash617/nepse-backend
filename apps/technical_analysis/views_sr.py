"""Support & Resistance Detection and Manual Level CRUD API views."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from django.core.cache import cache
from rest_framework import permissions, serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.indices.models import IndexSnapshot
from apps.prices.models import DailyPrice
from apps.securities.models import Security
from apps.technical_analysis.engines.support_resistance import (
    OHLCVBar,
    detect_support_resistance,
)
from apps.technical_analysis.models import ManualSRLevel

INDEX_SYMBOL_MAP: dict[str, int] = {
    "NEPSE": 58,
    "SENSITIVE": 57,
    "FLOAT": 62,
    "SENFLOAT": 63,
    "BANKING": 51,
    "HOTELS": 52,
    "OTHERS": 53,
    "HYDRO": 54,
    "DEVBANK": 55,
    "MANUFACTURING": 56,
    "NONLIFE": 59,
    "FINANCE": 60,
    "TRADING": 61,
    "MICROFINANCE": 64,
    "LIFE": 65,
    "MUTUALFUND": 66,
    "INVESTMENT": 67,
}


class ManualSRLevelSerializer(serializers.ModelSerializer):
    midpoint = serializers.SerializerMethodField()

    class Meta:
        model = ManualSRLevel
        fields = [
            "id",
            "symbol",
            "zone_type",
            "lower_price",
            "upper_price",
            "midpoint",
            "label",
            "notes",
            "is_hidden",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "symbol", "created_at", "updated_at"]

    def get_midpoint(self, obj: ManualSRLevel) -> float:
        return round((float(obj.lower_price) + float(obj.upper_price)) / 2.0, 2)


def _load_daily_bars(symbol: str) -> tuple[list[OHLCVBar], str | None]:
    """Load chronological daily OHLCV bars for any NEPSE stock or index."""
    sym = symbol.strip().upper()
    if sym in INDEX_SYMBOL_MAP:
        nepse_id = INDEX_SYMBOL_MAP[sym]
        rows = (
            IndexSnapshot.objects.filter(index__nepse_id=nepse_id)
            .order_by("trading_date")
            .values_list("trading_date", "open", "high", "low", "close", "turnover", "volume")
        )
        bars: list[OHLCVBar] = []
        for d, o, h, lo, c, to, v in rows:
            c_val = float(c or 0)
            if c_val <= 0:
                continue
            o_val = float(o or c_val)
            h_val = max(float(h or c_val), o_val, c_val)
            l_val = min(float(lo or c_val), o_val, c_val)
            vol_val = float(to or v or 0)
            bars.append(OHLCVBar(d, o_val, h_val, l_val, c_val, vol_val))
        # Use recent 1000 sessions (~4.5 years) for fast, responsive calculations while preserving multi-year levels
        bars = bars[-1000:]
        return bars, (bars[-1].trading_date.isoformat() if bars else None)

    security = Security.objects.filter(symbol__iexact=sym).first()
    if not security:
        return [], None

    rows = (
        DailyPrice.objects.filter(security=security)
        .order_by("trading_date")
        .values_list("trading_date", "open", "high", "low", "close", "ltp", "volume")
    )
    bars = []
    for d, o, h, lo, c, ltp, v in rows:
        c_val = float(c or ltp or 0)
        if c_val <= 0:
            continue
        o_val = float(o or c_val)
        h_val = max(float(h or c_val), o_val, c_val)
        l_val = min(float(lo or c_val), o_val, c_val)
        vol_val = float(v or 0)
        bars.append(OHLCVBar(d, o_val, h_val, l_val, c_val, vol_val))
    bars = bars[-1000:]
    return bars, (bars[-1].trading_date.isoformat() if bars else None)


class StockSupportResistanceView(APIView):
    """GET /api/v1/technical/stocks/<symbol>/support-resistance/"""

    permission_classes = [permissions.AllowAny]

    def get(self, request, symbol: str) -> Response:
        sym = symbol.strip().upper()
        sensitivity = (request.query_params.get("sensitivity") or "medium").lower()
        if sensitivity not in ("low", "medium", "high", "custom"):
            sensitivity = "medium"

        tfs_raw = request.query_params.get("timeframes") or "1D,1W,1M"
        timeframes = [t.strip().upper() for t in tfs_raw.split(",") if t.strip()]
        include_historical = (
            request.query_params.get("include_historical", "true").lower() in ("1", "true", "yes")
        )
        custom_lookback = request.query_params.get("lookback")
        custom_atr_mult = request.query_params.get("atr_mult")
        custom_min_touches = request.query_params.get("min_touches")

        # Determine latest date for cache key invalidation on new market data
        if sym in INDEX_SYMBOL_MAP:
            latest_obj = (
                IndexSnapshot.objects.filter(index__nepse_id=INDEX_SYMBOL_MAP[sym])
                .order_by("-trading_date")
                .values_list("trading_date", flat=True)
                .first()
            )
            latest_key = latest_obj.isoformat() if latest_obj else "empty"
        else:
            latest_obj = (
                DailyPrice.objects.filter(security__symbol__iexact=sym)
                .order_by("-trading_date")
                .values_list("trading_date", flat=True)
                .first()
            )
            latest_key = latest_obj.isoformat() if latest_obj else "empty"

        cache_key = (
            f"sr:v2:{sym}:{latest_key}:{sensitivity}:{','.join(sorted(timeframes))}:"
            f"{include_historical}:{custom_lookback}:{custom_atr_mult}:{custom_min_touches}"
        )
        result = cache.get(cache_key)

        if result is None:
            bars, _ = _load_daily_bars(sym)
            if not bars:
                return Response(
                    {"detail": f"No historical OHLCV data found for {sym}."},
                    status=status.HTTP_404_NOT_FOUND,
                )
            result = detect_support_resistance(
                daily_bars=bars,
                sensitivity=sensitivity,
                timeframes=timeframes,
                include_historical=include_historical,
                custom_lookback=int(custom_lookback) if custom_lookback else None,
                custom_atr_mult=float(custom_atr_mult) if custom_atr_mult else None,
                custom_min_touches=int(custom_min_touches) if custom_min_touches else None,
            )
            result["symbol"] = sym
            cache.set(cache_key, result, timeout=3600)

        # Attach user-specific manual levels (never cached across users)
        manual_levels: list[dict] = []
        if request.user and request.user.is_authenticated:
            qs = ManualSRLevel.objects.filter(user=request.user, symbol=sym)
            manual_levels = list(ManualSRLevelSerializer(qs, many=True).data)

        return Response({**result, "manual_levels": manual_levels})


class ManualSRLevelListCreateView(APIView):
    """GET/POST /api/v1/technical/stocks/<symbol>/manual-levels/"""

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, symbol: str) -> Response:
        sym = symbol.strip().upper()
        qs = ManualSRLevel.objects.filter(user=request.user, symbol=sym)
        return Response(ManualSRLevelSerializer(qs, many=True).data)

    def post(self, request, symbol: str) -> Response:
        sym = symbol.strip().upper()
        try:
            lo = Decimal(str(request.data.get("lower_price", "")))
            hi = Decimal(str(request.data.get("upper_price", lo)))
        except (InvalidOperation, TypeError):
            return Response(
                {"detail": "Valid numeric lower_price and upper_price are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if lo <= 0 or hi <= 0:
            return Response(
                {"detail": "Prices must be greater than zero."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if lo > hi:
            lo, hi = hi, lo

        ztype = str(request.data.get("zone_type") or "support").lower()
        if ztype not in ("support", "resistance"):
            ztype = "support"

        level = ManualSRLevel.objects.create(
            user=request.user,
            symbol=sym,
            zone_type=ztype,
            lower_price=lo,
            upper_price=hi,
            label=str(request.data.get("label") or "")[:120],
            notes=str(request.data.get("notes") or ""),
            is_hidden=bool(request.data.get("is_hidden", False)),
        )
        return Response(ManualSRLevelSerializer(level).data, status=status.HTTP_201_CREATED)


class ManualSRLevelDetailView(APIView):
    """PATCH/DELETE /api/v1/technical/manual-levels/<pk>/"""

    permission_classes = [permissions.IsAuthenticated]

    def patch(self, request, pk: int) -> Response:
        level = ManualSRLevel.objects.filter(pk=pk, user=request.user).first()
        if not level:
            return Response({"detail": "Manual level not found."}, status=status.HTTP_404_NOT_FOUND)

        if "zone_type" in request.data and request.data["zone_type"] in ("support", "resistance"):
            level.zone_type = request.data["zone_type"]
        if "lower_price" in request.data:
            level.lower_price = Decimal(str(request.data["lower_price"]))
        if "upper_price" in request.data:
            level.upper_price = Decimal(str(request.data["upper_price"]))
        if level.lower_price > level.upper_price:
            level.lower_price, level.upper_price = level.upper_price, level.lower_price
        if "label" in request.data:
            level.label = str(request.data["label"])[:120]
        if "notes" in request.data:
            level.notes = str(request.data["notes"])
        if "is_hidden" in request.data:
            level.is_hidden = bool(request.data["is_hidden"])

        level.save()
        return Response(ManualSRLevelSerializer(level).data)

    def delete(self, request, pk: int) -> Response:
        deleted, _ = ManualSRLevel.objects.filter(pk=pk, user=request.user).delete()
        if not deleted:
            return Response({"detail": "Manual level not found."}, status=status.HTTP_404_NOT_FOUND)
        return Response(status=status.HTTP_204_NO_CONTENT)
