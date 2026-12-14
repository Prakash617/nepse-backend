"""Portfolio models.

User-owned NEPSE stock holdings synced across desktop and mobile PWA devices.
"""

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models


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
