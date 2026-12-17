"""Management command to sync security details (face_value, paid_up_value, listing_date) from NEPSE."""

import logging
import time

from django.core.management.base import BaseCommand
from django.db.models import Q

from apps.securities.models import Security
from apps.securities.services import _build_sector_lookup, apply_security_detail
from integrations.nepse import NepseClient

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Sync face_value, paid_up_value, and listing_date from NEPSE /api/nots/security/{id}."

    def add_arguments(self, parser):
        parser.add_argument(
            "--symbol",
            type=str,
            help="Sync only a specific symbol (e.g. PMHPL).",
        )
        parser.add_argument(
            "--missing-only",
            action="store_true",
            help="Only sync securities where listing_date, face_value, or paid_up_value is null.",
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=0,
            help="Maximum number of securities to process (0 = all).",
        )
        parser.add_argument(
            "--delay",
            type=float,
            default=0.1,
            help="Delay in seconds between upstream requests (default: 0.1).",
        )

    def handle(self, *args, **options):
        qs = Security.objects.exclude(nepse_id__isnull=True).order_by("symbol")

        if options["symbol"]:
            qs = qs.filter(symbol__iexact=options["symbol"].strip())
        elif options["missing_only"]:
            qs = qs.filter(
                Q(listing_date__isnull=True)
                | Q(face_value__isnull=True)
                | Q(paid_up_value__isnull=True)
            )

        if options["limit"] and options["limit"] > 0:
            qs = qs[: options["limit"]]

        securities = list(qs)
        total = len(securities)
        self.stdout.write(f"Syncing security details for {total} securities from NEPSE...")

        client = NepseClient()
        sector_lookup = _build_sector_lookup()
        delay = max(0.0, float(options["delay"]))

        updated = 0
        skipped = 0
        failed = 0

        for idx, sec in enumerate(securities, start=1):
            try:
                payload = client.get_security_detail(sec.nepse_id)
                if apply_security_detail(sec, payload, sector_lookup=sector_lookup):
                    updated += 1
                else:
                    skipped += 1
            except Exception as exc:
                logger.warning("Failed to sync detail for %s (id=%s): %s", sec.symbol, sec.nepse_id, exc)
                failed += 1

            if idx % 50 == 0 or idx == total:
                self.stdout.write(
                    f"  Progress: {idx}/{total} (updated={updated}, skipped={skipped}, failed={failed})"
                )

            if delay > 0 and idx < total:
                time.sleep(delay)

        self.stdout.write(
            self.style.SUCCESS(
                f"Done: updated={updated}, skipped={skipped}, failed={failed}, total={total}"
            )
        )
