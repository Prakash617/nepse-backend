"""Management command to sync fundamental metrics (EPS, P/E, BVPS, PBV, ROE, etc.)."""

import time

from django.core.management.base import BaseCommand

from apps.fundamentals.fetcher import sync_security_fundamental_metrics
from apps.securities.models import Security


class Command(BaseCommand):
    help = "Sync fundamental metrics (EPS, P/E, Book Value, PBV, ROE) from MeroLagani."

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--symbol",
            type=str,
            help="Sync a single security symbol (e.g., HATHY).",
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=0,
            help="Limit number of securities to sync (0 = all).",
        )
        parser.add_argument(
            "--delay",
            type=float,
            default=0.35,
            help="Delay in seconds between requests.",
        )

    def handle(self, *args, **options) -> None:
        symbol = options.get("symbol")
        limit = options.get("limit") or 0
        delay = options.get("delay") or 0.35

        if symbol:
            qs = Security.objects.filter(symbol__iexact=symbol.strip())
        else:
            qs = Security.objects.filter(is_active=True).order_by("symbol")
            if limit > 0:
                qs = qs[:limit]

        total = qs.count()
        synced = 0
        failed = 0

        self.stdout.write(f"Syncing fundamental metrics for {total} security(s)...")
        for idx, sec in enumerate(qs, start=1):
            result = sync_security_fundamental_metrics(sec)
            if result is not None:
                synced += 1
                self.stdout.write(
                    f"[{idx}/{total}] {sec.symbol}: EPS={result.eps}, P/E={result.pe_ratio}, "
                    f"BVPS={result.book_value}, PBV={result.pbv}, ROE={result.roe}%"
                )
            else:
                failed += 1
                self.stdout.write(self.style.WARNING(f"[{idx}/{total}] {sec.symbol}: failed"))

            if idx < total and delay > 0:
                time.sleep(delay)

        self.stdout.write(
            self.style.SUCCESS(f"Done! Synced={synced}, Failed={failed}, Total={total}")
        )
