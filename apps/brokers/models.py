"""Broker directory and aggregated daily floorsheet summary models."""

from django.db import models


class Broker(models.Model):
    """A NEPSE registered stock broker."""

    broker_no = models.CharField(max_length=16, unique=True, db_index=True)
    name = models.CharField(max_length=200)
    tms_link = models.CharField(max_length=200, blank=True, default="")
    is_active = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["broker_no"]

    def __str__(self) -> str:
        return f"Broker {self.broker_no} - {self.name}"


class DailyBrokerSummary(models.Model):
    """Aggregated daily buy/sell/matching floorsheet summary per (date, broker, security)."""

    trading_date = models.DateField(db_index=True)
    broker = models.ForeignKey(Broker, on_delete=models.CASCADE, related_name="daily_summaries")
    security = models.ForeignKey(
        "securities.Security", on_delete=models.CASCADE, related_name="broker_summaries"
    )

    buy_qty = models.BigIntegerField(default=0)
    buy_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    buy_trades = models.IntegerField(default=0)

    sell_qty = models.BigIntegerField(default=0)
    sell_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    sell_trades = models.IntegerField(default=0)

    match_qty = models.BigIntegerField(default=0)
    match_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)

    class Meta:
        unique_together = [("trading_date", "broker", "security")]
        indexes = [
            models.Index(fields=["trading_date", "security"]),
            models.Index(fields=["trading_date", "broker"]),
        ]
        ordering = ["-trading_date", "-buy_amount"]

    def __str__(self) -> str:
        return f"{self.trading_date} | B{self.broker.broker_no} | {self.security.symbol}"
