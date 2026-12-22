"""Multi-Source NEPSE News Aggregator & Anti-Fake-News Cross-Verification.

Fetches stock headlines across multiple independent Nepal financial outlets
(ShareSansar, MeroLagani, Bizmandu, NepaliPaisa, and broad Nepal financial RSS),
filters to whitelisted publishers, cross-verifies multi-source consensus, and
flags corroborated positive or negative catalysts for the AI Auto-Trader.
"""

from __future__ import annotations

import html
import logging
import re
from typing import Any
from urllib.parse import quote_plus

import requests
from django.core.cache import cache

logger = logging.getLogger(__name__)

TRUSTED_SOURCES = (
    "sharesansar",
    "merolagani",
    "bizmandu",
    "nepalipaisa",
    "arthasarokar",
    "sharehub",
    "onlinekhabar",
    "kathmandupost",
    "myrepublica",
    "thehimalayantimes",
    "nepalnews",
    "fiscalnepal",
    "investopaper",
    "newbusinessage",
)

POSITIVE_KEYWORDS = (
    "dividend",
    "bonus",
    "profit surge",
    "net profit",
    "profit jumps",
    "profit rises",
    "profit grows",
    "profit up",
    "right share",
    "rights share",
    "agm",
    "approved",
    "expansion",
    "merger",
    "acquisition",
    "record profit",
    "strong growth",
)

NEGATIVE_KEYWORDS = (
    "fraud",
    "scam",
    "penalty",
    "fine",
    "sebon action",
    "suspended",
    "trading halt",
    "bankruptcy",
    "default",
    "net loss",
    "loss widens",
    "profit plunges",
    "profit drops",
    "profit falls",
    "investigation",
    "arrest",
    "warning",
    "downgrade",
    "npl surges",
)


def _clean_xml(text: str) -> str:
    text = re.sub(r"<!\[CDATA\[([\s\S]*?)\]\]>", r"\1", text)
    return html.unescape(text).strip()


def _is_trusted_source(source_name: str, link: str) -> bool:
    hay = f"{source_name} {link}".lower()
    return any(tok in hay for tok in TRUSTED_SOURCES)


def _fetch_google_rss(query: str, timeout: int = 8) -> list[dict[str, str]]:
    url = (
        f"https://news.google.com/rss/search?q={quote_plus(query)}"
        "&hl=en-NP&gl=NP&ceid=NP:en"
    )
    try:
        res = requests.get(
            url,
            headers={"User-Agent": "Mozilla/5.0 (compatible; NEPSEPlatform/1.0)"},
            timeout=timeout,
        )
        if res.status_code != 200:
            return []
        xml = res.text
    except Exception as exc:
        logger.debug("News RSS fetch error for '%s': %s", query, exc)
        return []

    items: list[dict[str, str]] = []
    for block in re.findall(r"<item>([\s\S]*?)</item>", xml, flags=re.IGNORECASE)[:8]:
        t_m = re.search(r"<title>([\s\S]*?)</title>", block, flags=re.IGNORECASE)
        l_m = re.search(r"<link>([\s\S]*?)</link>", block, flags=re.IGNORECASE)
        d_m = re.search(r"<pubDate>([\s\S]*?)</pubDate>", block, flags=re.IGNORECASE)
        s_m = re.search(r"<source[^>]*>([\s\S]*?)</source>", block, flags=re.IGNORECASE)

        raw_title = _clean_xml(t_m.group(1)) if t_m else ""
        link = _clean_xml(l_m.group(1)) if l_m else ""
        source = _clean_xml(s_m.group(1)) if s_m else "Unknown"
        pub_date = _clean_xml(d_m.group(1)) if d_m else ""

        if not raw_title:
            continue
        title = raw_title
        if source and title.endswith(f" - {source}"):
            title = title[: -len(f" - {source}")].strip()

        items.append(
            {
                "title": title,
                "source": source,
                "link": link,
                "pub_date": pub_date,
                "trusted": _is_trusted_source(source, link),
            }
        )
    return items


def _classify_headline(title: str) -> str:
    low = title.lower()
    neg = any(k in low for k in NEGATIVE_KEYWORDS)
    pos = any(k in low for k in POSITIVE_KEYWORDS)
    if neg and not pos:
        return "negative"
    if pos and not neg:
        return "positive"
    return "neutral"


def verify_stock_news(symbol: str, company_name: str = "") -> dict[str, Any]:
    """Fetch & cross-verify recent news across multiple Nepal financial sources.

    Returns a structured verdict cached in Redis for 30 minutes:
    - verification: "verified_multi_source" | "single_trusted" | "none"
    - sentiment: "positive" | "negative" | "neutral"
    - block_buy: True ONLY when 2+ independent trusted sources report negative red flags
    - trusted_sources: list of distinct trusted outlets covering the stock
    - headlines: top verified headlines (max 4)
    """
    sym = symbol.strip().upper()
    cache_key = f"ai_fund_news_verify_v1:{sym}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    # Query 3 distinct source buckets for cross-verification
    queries = [
        f"{sym} site:sharesansar.com",
        f"{sym} site:merolagani.com",
        f'("{sym}" OR "{company_name}") NEPSE' if company_name else f"{sym} NEPSE stock Nepal",
    ]

    seen_titles: set[str] = set()
    trusted_items: list[dict[str, str]] = []

    for q in queries:
        for item in _fetch_google_rss(q):
            norm = re.sub(r"\W+", " ", item["title"].lower()).strip()
            if not norm or norm in seen_titles:
                continue
            seen_titles.add(norm)
            if item["trusted"]:
                item["sentiment"] = _classify_headline(item["title"])
                trusted_items.append(item)

    distinct_sources = sorted({i["source"] for i in trusted_items})
    pos_sources = {i["source"] for i in trusted_items if i["sentiment"] == "positive"}
    neg_sources = {i["source"] for i in trusted_items if i["sentiment"] == "negative"}

    if len(distinct_sources) >= 2:
        verification = "verified_multi_source"
    elif len(distinct_sources) == 1:
        verification = "single_trusted"
    else:
        verification = "none"

    if len(neg_sources) >= 2:
        sentiment = "negative"
        block_buy = True
    elif len(pos_sources) >= 2 and len(neg_sources) == 0:
        sentiment = "positive"
        block_buy = False
    elif len(neg_sources) > len(pos_sources):
        sentiment = "negative"
        block_buy = False  # Single uncorroborated negative item does not hard-block; flagged for AI review
    elif len(pos_sources) > len(neg_sources):
        sentiment = "positive"
        block_buy = False
    else:
        sentiment = "neutral"
        block_buy = False

    result = {
        "symbol": sym,
        "verification": verification,
        "sentiment": sentiment,
        "block_buy": block_buy,
        "sources_count": len(distinct_sources),
        "trusted_sources": distinct_sources[:5],
        "headlines": [
            {
                "title": i["title"],
                "source": i["source"],
                "sentiment": i["sentiment"],
                "link": i.get("link", ""),
                "pub_date": i.get("pub_date", ""),
            }
            for i in trusted_items[:8]
        ],
    }

    # Persist verified news articles directly onto the stock record in Postgres
    try:
        from apps.securities.models import Security, StockNews

        sec = Security.objects.filter(symbol__iexact=sym).first()
        if sec and trusted_items:
            for item in trusted_items[:12]:
                StockNews.objects.update_or_create(
                    security=sec,
                    title=item["title"][:500],
                    defaults={
                        "source": (item.get("source") or "")[:120],
                        "url": (item.get("link") or "")[:1000],
                        "sentiment": item.get("sentiment") or "neutral",
                        "is_trusted": bool(item.get("trusted", True)),
                        "verification": verification,
                        "published_at": (item.get("pub_date") or "")[:80],
                    },
                )
    except Exception as exc:
        logger.debug("Failed to persist StockNews for %s: %s", sym, exc)

    cache.set(cache_key, result, timeout=1800)  # 30 minutes
    return result
