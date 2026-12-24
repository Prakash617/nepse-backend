"""Portfolio models.

User-owned NEPSE stock holdings synced across desktop and mobile PWA devices.
"""

from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone


class PortfolioHolding(models.Model):
    """A user's stock holding lot in their NEPSE portfolio."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="portfolio_holdings",
        help_text="The user who owns this holding.",
    )
    symbol = models.CharField(
        max_length=20,
        db_index=True,
        help_text="NEPSE stock ticker symbol (uppercase, e.g. NABIL, NFS).",
    )
    quantity = models.PositiveIntegerField(
        validators=[MinValueValidator(1)],
        help_text="Number of shares (kitta).",
    )
    buy_price = models.DecimalField(
        max_digits=14,
        decimal_places=4,
        validators=[MinValueValidator(0.0001)],
        help_text="Weighted average cost / buy price per share in NPR.",
    )
    bought_date = models.DateField(
        null=True,
        blank=True,
        help_text="Purchase date (AD, YYYY-MM-DD) used for 365-day CGT rate (5% vs 7.5%).",
    )
    is_long_term = models.BooleanField(
        default=False,
        help_text="Manual override indicating long-term holding (>= 365 days, 5% CGT).",
    )
    notes = models.TextField(
        blank=True,
        default="",
        help_text="Optional user notes for this holding.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "-created_at"]
        indexes = [
            models.Index(fields=["user", "symbol"]),
        ]
        verbose_name = "Portfolio Holding"
        verbose_name_plural = "Portfolio Holdings"

    def save(self, *args, **kwargs):
        if self.symbol:
            self.symbol = self.symbol.strip().upper()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.user.username} - {self.symbol} ({self.quantity} @ {self.buy_price})"


class PortfolioTransaction(models.Model):
    """Recorded sell (or buy) transaction for realized P&L and trade history."""

    class TransactionType(models.TextChoices):
        SELL = "SELL", "Sell"
        BUY = "BUY", "Buy"
        BONUS = "BONUS", "Bonus Share"
        RIGHT = "RIGHT", "Right Share"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="portfolio_transactions",
        help_text="The user who owns this transaction.",
    )
    holding = models.ForeignKey(
        PortfolioHolding,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="transactions",
        help_text="Source holding lot (null if fully sold/deleted).",
    )
    symbol = models.CharField(
        max_length=20,
        db_index=True,
        help_text="NEPSE stock ticker symbol (uppercase).",
    )
    transaction_type = models.CharField(
        max_length=10,
        choices=TransactionType.choices,
        default=TransactionType.SELL,
    )
    quantity = models.PositiveIntegerField(
        validators=[MinValueValidator(1)],
        help_text="Number of shares (kitta) sold.",
    )
    buy_price = models.DecimalField(
        max_digits=14,
        decimal_places=4,
        validators=[MinValueValidator(0.0001)],
        help_text="WACC / buy price per share at time of sale in NPR.",
    )
    sell_price = models.DecimalField(
        max_digits=14,
        decimal_places=4,
        validators=[MinValueValidator(0)],
        help_text="Execution sell price (or par/cost value for bonus/right shares) in NPR.",
    )
    fiscal_year = models.CharField(
        max_length=20,
        blank=True,
        default="",
        help_text="Fiscal year for corporate actions (e.g. '2081/82').",
    )
    bonus_percent = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Bonus or right share percentage applied.",
    )
    sold_date = models.DateField(
        default=timezone.localdate,
        help_text="Sale date (AD, YYYY-MM-DD).",
    )
    is_long_term = models.BooleanField(
        default=False,
        help_text="Whether 5% long-term CGT applied (>= 365 days) vs 7.5% short-term.",
    )
    gross_amount = models.DecimalField(max_digits=16, decimal_places=2, default=Decimal("0.00"))
    cost_basis = models.DecimalField(max_digits=16, decimal_places=2, default=Decimal("0.00"))
    broker_fee = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    sebon_fee = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    dp_charge = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("25.00"))
    cgt = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    total_fees = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    net_receivable = models.DecimalField(max_digits=16, decimal_places=2, default=Decimal("0.00"))
    realized_pnl = models.DecimalField(max_digits=16, decimal_places=2, default=Decimal("0.00"))
    realized_pnl_pct = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))
    notes = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-sold_date", "-created_at"]
        indexes = [
            models.Index(fields=["user", "symbol"]),
            models.Index(fields=["user", "-sold_date"]),
        ]
        verbose_name = "Portfolio Transaction"
        verbose_name_plural = "Portfolio Transactions"

    def save(self, *args, **kwargs):
        if self.symbol:
            self.symbol = self.symbol.strip().upper()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.user.username} - {self.transaction_type} {self.symbol} ({self.quantity} @ {self.sell_price})"
