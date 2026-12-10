"""Management command to sync NEPSE brokers and daily floorsheet summaries."""

from django.core.management.base import BaseCommand

from apps.brokers.services import sync_brokers, sync_floorsheet


class Command(BaseCommand):
    help = "Sync NEPSE broker directory and aggregate daily floorsheet into DailyBrokerSummary."

    def add_arguments(self, parser):
        parser.add_argument("--brokers-only", action="store_true", help="Only sync broker directory.")
        parser.add_argument("--delay", type=float, default=0.25, help="Delay between floorsheet pages (s).")

    def handle(self, *args, **options):
        self.stdout.write("Syncing NEPSE brokers...")
        b_res = sync_brokers()
        self.stdout.write(f"Brokers synced: {b_res}")
        if options["brokers_only"]:
            return
        self.stdout.write("Syncing NEPSE floorsheet (this takes ~30-60s)...")
        f_res = sync_floorsheet(delay_seconds=options["delay"])
        self.stdout.write(self.style.SUCCESS(f"Floorsheet sync complete: {f_res}"))
