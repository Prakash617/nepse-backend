"""Security synchronization Celery tasks."""

import logging

from celery import shared_task

from apps.securities.services import _build_sector_lookup, apply_security_detail, sync_securities
from integrations.nepse import NepseClient, NepseError

logger = logging.getLogger(__name__)


@shared_task(name="securities.sync_securities")
def sync_securities_task() -> dict:
    """Synchronize securities from NEPSE upstream.

    Thin wrapper around the service layer.
    """
    try:
        client = NepseClient()
        securities_data = client.get_securities()
    except NepseError as e:
        logger.error("Failed to fetch securities: %s", e)
        raise

    result = sync_securities(securities_data)
    return {
        "created": result.created,
        "updated": result.updated,
        "skipped": result.skipped,
        "failed": result.failed,
        "errors": result.errors,
    }


@shared_task(name="securities.sync_security_details")
def sync_security_details_task(missing_only: bool = True, delay: float = 0.1) -> dict:
    """Sync face_value, paid_up_value, and listing_date from NEPSE /security/{id}."""
    import time

    from django.db.models import Q

    from apps.securities.models import Security

    qs = Security.objects.exclude(nepse_id__isnull=True).order_by("symbol")
    if missing_only:
        qs = qs.filter(
            Q(listing_date__isnull=True)
            | Q(face_value__isnull=True)
            | Q(paid_up_value__isnull=True)
        )

    client = NepseClient()
    sector_lookup = _build_sector_lookup()
    updated = 0
    skipped = 0
    failed = 0

    for sec in qs:
        try:
            payload = client.get_security_detail(sec.nepse_id)
            if apply_security_detail(sec, payload, sector_lookup=sector_lookup):
                updated += 1
            else:
                skipped += 1
        except Exception as exc:
            logger.warning("Failed to sync detail for %s (id=%s): %s", sec.symbol, sec.nepse_id, exc)
            failed += 1
        if delay > 0:
            time.sleep(delay)

    return {"updated": updated, "skipped": skipped, "failed": failed}
