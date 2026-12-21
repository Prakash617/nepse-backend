"""Fundamental metrics fetcher from MeroLagani."""

from __future__ import annotations

import logging
import re
import urllib.request
from decimal import Decimal, InvalidOperation
from typing import Any

from apps.fundamentals.models import FundamentalMetrics
from apps.securities.models import Security

logger = logging.getLogger(__name__)

MEROLAGANI_URL = "https://merolagani.com/CompanyDetail.aspx?symbol={symbol}"
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"


def _parse_decimal(raw: str | None) -> Decimal | None:
    if not raw:
        return None
    cleaned = raw.replace(",", "").replace("%", "").strip()
    match = re.search(r"-?\d+(?:\.\d+)?", cleaned)
    if not match:
        return None
    try:
        return Decimal(match.group(0))
    except InvalidOperation:
        return None


def _parse_int(raw: str | None) -> int | None:
    dec = _parse_decimal(raw)
    if dec is None:
        return None
    try:
        return int(dec)
    except (ValueError, OverflowError):
        return None


def fetch_merolagani_fundamentals(symbol: str, timeout: int = 25) -> dict[str, Any] | None:
    """Fetch and parse fundamental metrics for a NEPSE symbol from MeroLagani."""
    sym = symbol.strip().upper()
    url = MEROLAGANI_URL.format(symbol=sym)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            html = resp.read().decode("utf-8", "ignore")
    except Exception as exc:
        logger.warning("Failed to fetch MeroLagani fundamentals for %s: %s", sym, exc)
        return None

    rows = re.findall(r"<th[^>]*>(.*?)</th>\s*<td[^>]*>(.*?)</td>", html, re.S | re.I)
    parsed: dict[str, str] = {}
    for k, v in rows:
        k_clean = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", k)).strip().lower()
        v_clean = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", v)).strip()
        if k_clean and k_clean not in parsed:
            parsed[k_clean] = v_clean

    if not parsed:
        return None

    eps_raw = parsed.get("eps", "")
    eps = _parse_decimal(eps_raw)
    eps_period = ""
    period_match = re.search(r"\(([^)]+)\)", eps_raw)
    if period_match:
        eps_period = period_match.group(1).strip()

    pe_ratio = _parse_decimal(parsed.get("p/e ratio"))
    book_value = _parse_decimal(parsed.get("book value"))
    pbv = _parse_decimal(parsed.get("pbv"))
    shares_outstanding = _parse_int(parsed.get("shares outstanding") or parsed.get("listed shares"))
    market_cap = _parse_decimal(parsed.get("market capitalization"))
    paid_up_capital = _parse_decimal(parsed.get("total paidup value"))
    face_value = _parse_decimal(parsed.get("paidup value"))
    avg_120_day = _parse_decimal(parsed.get("120 day average"))
    avg_180_day = _parse_decimal(parsed.get("180 day average"))
    one_year_yield = _parse_decimal(parsed.get("1 year yield"))

    high_52_week = None
    low_52_week = None
    range_raw = parsed.get("52 weeks high - low", "")
    if "-" in range_raw:
        parts = range_raw.split("-", 1)
        high_52_week = _parse_decimal(parts[0])
        low_52_week = _parse_decimal(parts[1])

    roe = None
    if eps is not None and book_value is not None and book_value > 0:
        try:
            roe = ((eps / book_value) * Decimal("100")).quantize(Decimal("0.01"))
        except InvalidOperation:
            roe = None

    return {
        "eps": eps,
        "eps_period": eps_period,
        "pe_ratio": pe_ratio,
        "book_value": book_value,
        "pbv": pbv,
        "roe": roe,
        "shares_outstanding": shares_outstanding,
        "market_cap": market_cap,
        "paid_up_capital": paid_up_capital,
        "face_value": face_value,
        "avg_120_day": avg_120_day,
        "avg_180_day": avg_180_day,
        "one_year_yield": one_year_yield,
        "high_52_week": high_52_week,
        "low_52_week": low_52_week,
        "source": "merolagani",
    }


def sync_security_fundamental_metrics(security: Security) -> FundamentalMetrics | None:
    """Fetch and upsert FundamentalMetrics for a given Security."""
    data = fetch_merolagani_fundamentals(security.symbol)
    if not data:
        return None
    obj, _ = FundamentalMetrics.objects.update_or_create(
        security=security,
        defaults=data,
    )
    return obj
