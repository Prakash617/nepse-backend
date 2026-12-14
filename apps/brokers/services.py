"""Services to sync NEPSE brokers and aggregate daily floorsheet data."""

import logging
import time
from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Any

from django.core.cache import cache
from django.db import transaction

from apps.brokers.models import Broker, DailyBrokerSummary
from apps.securities.models import Security
from integrations.nepse.client import NepseClient

logger = logging.getLogger(__name__)


def sync_brokers(client: NepseClient | None = None) -> dict[str, int]:
    """Fetch all NEPSE member brokers and upsert into Broker table."""
    client = client or NepseClient()
    resp = client._post(
        "/api/nots/member",
        payload={
            "memberName": "",
            "contactPerson": "",
            "contactNumber": "",
            "memberCode": "",
            "provinceId": 0,
            "districtId": 0,
            "municipalityId": 0,
            "isDealer": "Y",
        },
        params={"size": 250, "page": 0},
    )
    items = resp.get("content", []) if isinstance(resp, dict) else []
    created = updated = 0
    for item in items:
        code = str(item.get("memberCode") or "").strip()
        if not code:
            continue
        name = (item.get("memberName") or f"Broker {code}").strip()
        tms = ""
        tms_map = item.get("memberTMSLinkMapping")
        if isinstance(tms_map, dict):
            tms = (tms_map.get("tmsLink") or "").strip()
        is_active = item.get("activeStatus", "A") == "A"
        _, was_created = Broker.objects.update_or_create(
            broker_no=code,
            defaults={"name": name, "tms_link": tms, "is_active": is_active},
        )
        if was_created:
            created += 1
        else:
            updated += 1
    logger.info("Broker directory sync complete: created=%d updated=%d", created, updated)
    return {"created": created, "updated": updated, "total": len(items)}


def sync_floorsheet(
    client: NepseClient | None = None,
    page_size: int = 500,
    delay_seconds: float = 0.25,
) -> dict[str, Any]:
    """Fetch paginated NEPSE floorsheet and store aggregated DailyBrokerSummary rows."""
    client = client or NepseClient()

    # Ensure broker directory is populated
    if Broker.objects.count() < 50:
        sync_brokers(client=client)

    broker_map: dict[str, Broker] = {b.broker_no: b for b in Broker.objects.all()}
    sec_map: dict[str, Security] = {s.symbol.upper(): s for s in Security.objects.all()}

    # Aggregate in memory: (business_date, broker_no, symbol) -> counters
    agg: dict[tuple[str, str, str], dict[str, Any]] = defaultdict(
        lambda: {
            "buy_qty": 0,
            "buy_amount": Decimal("0"),
            "buy_trades": 0,
            "sell_qty": 0,
            "sell_amount": Decimal("0"),
            "sell_trades": 0,
            "match_qty": 0,
            "match_amount": Decimal("0"),
        }
    )

    total_trades_fetched = 0
    pages_fetched = 0
    page = 0
    total_pages = 1
    dates_seen: set[str] = set()

    while page < total_pages:
        resp = client._post(
            "/api/nots/nepse-data/floorsheet",
            payload_type="default",
            params={"page": page, "size": page_size, "sort": "contractId,desc"},
        )
        fs = resp.get("floorsheets", resp) if isinstance(resp, dict) else {}
        content = fs.get("content", []) if isinstance(fs, dict) else []
        if page == 0:
            total_pages = int(fs.get("totalPages") or 1)
            logger.info(
                "Floorsheet totalElements=%s totalPages=%d (size=%d)",
                fs.get("totalElements"),
                total_pages,
                page_size,
            )
        if not content:
            break

        for row in content:
            sym = (row.get("stockSymbol") or "").upper().strip()
            b_date = (row.get("businessDate") or "").strip()
            buyer = str(row.get("buyerMemberId") or "").strip()
            seller = str(row.get("sellerMemberId") or "").strip()
            if not sym or not b_date or sym not in sec_map:
                continue

            dates_seen.add(b_date)
            qty = int(row.get("contractQuantity") or 0)
            amt = Decimal(str(row.get("contractAmount") or "0"))

            if buyer:
                if buyer not in broker_map:
                    broker_map[buyer], _ = Broker.objects.get_or_create(
                        broker_no=buyer,
                        defaults={"name": (row.get("buyerBrokerName") or f"Broker {buyer}").strip()},
                    )
                entry = agg[(b_date, buyer, sym)]
                entry["buy_qty"] += qty
                entry["buy_amount"] += amt
                entry["buy_trades"] += 1

            if seller:
                if seller not in broker_map:
                    broker_map[seller], _ = Broker.objects.get_or_create(
                        broker_no=seller,
                        defaults={"name": (row.get("sellerBrokerName") or f"Broker {seller}").strip()},
                    )
                entry = agg[(b_date, seller, sym)]
                entry["sell_qty"] += qty
                entry["sell_amount"] += amt
                entry["sell_trades"] += 1

            if buyer and buyer == seller:
                entry = agg[(b_date, buyer, sym)]
                entry["match_qty"] += qty
                entry["match_amount"] += amt

            total_trades_fetched += 1

        pages_fetched += 1
        page += 1
        if page < total_pages and delay_seconds > 0:
            time.sleep(delay_seconds)

    if not agg:
        return {
            "trades_fetched": total_trades_fetched,
            "pages_fetched": pages_fetched,
            "summaries_saved": 0,
            "dates": [],
        }

    # Replace daily summaries atomically for the fetched business dates
    parsed_dates = [date.fromisoformat(d) for d in dates_seen]
    objs = [
        DailyBrokerSummary(
            trading_date=date.fromisoformat(b_date),
            broker=broker_map[broker_no],
            security=sec_map[sym],
            buy_qty=vals["buy_qty"],
            buy_amount=vals["buy_amount"],
            buy_trades=vals["buy_trades"],
            sell_qty=vals["sell_qty"],
            sell_amount=vals["sell_amount"],
            sell_trades=vals["sell_trades"],
            match_qty=vals["match_qty"],
            match_amount=vals["match_amount"],
        )
        for (b_date, broker_no, sym), vals in agg.items()
    ]

    with transaction.atomic():
        DailyBrokerSummary.objects.filter(trading_date__in=parsed_dates).delete()
        DailyBrokerSummary.objects.bulk_create(objs, batch_size=1000)

    # Clear broker cache version
    cache.set("brokers_cache_version", int(time.time()), timeout=86400 * 7)

    result = {
        "trades_fetched": total_trades_fetched,
        "pages_fetched": pages_fetched,
        "summaries_saved": len(objs),
        "dates": sorted(dates_seen),
    }
    logger.info("Floorsheet sync complete: %s", result)
    return result
