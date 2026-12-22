"""Security models.

Represents a listed security/instrument on NEPSE.
Fields derived from parse_securities_list() upstream response.
"""

from django.db import models


class Security(models.Model):
    """A listed security on NEPSE.

    Supports multiple security types (ordinary shares, debentures, mutual funds, etc.)
    based on actual upstream data. Sector is a ForeignKey with a nullable constraint
    because upstream sector data may be incomplete or use string names that don't
    exactly match our Sector records.
    """

    nepse_id = models.PositiveIntegerField(
        unique=True,
        help_text="Upstream NEPSE security/company ID.",
    )
    symbol = models.CharField(
        max_length=20,
        unique=True,
        db_index=True,
        help_text="Stock ticker symbol (e.g., 'NABIL').",
    )
    company_name = models.CharField(
        max_length=300,
        help_text="Full company/instrument name.",
    )
    sector = models.ForeignKey(
        "sectors.Sector",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="securities",
        help_text="Market sector this security belongs to.",
    )
    security_type = models.CharField(
        max_length=50,
        blank=True,
        default="",
        help_text="Type of security (e.g., 'Ordinary Share', 'Debenture').",
    )
    listing_date = models.DateField(
        null=True,
        blank=True,
        help_text="Date the security was listed on NEPSE.",
    )
    paid_up_value = models.DecimalField(
        max_digits=18,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Total paid-up capital / value.",
    )
    face_value = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Face value per share.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["symbol"]
        verbose_name = "Security"
        verbose_name_plural = "Securities"

    def __str__(self) -> str:
        return f"{self.symbol} - {self.company_name}"


class StockNews(models.Model):
    """Persistent multi-source verified news articles stored per stock."""

    security = models.ForeignKey(
        Security,
        on_delete=models.CASCADE,
        related_name="news_articles",
    )
    title = models.CharField(max_length=500)
    source = models.CharField(max_length=120, blank=True, default="")
    url = models.URLField(max_length=1000, blank=True, default="")
    summary = models.TextField(blank=True, default="")
    sentiment = models.CharField(max_length=16, default="neutral", db_index=True)
    is_trusted = models.BooleanField(default=True)
    verification = models.CharField(max_length=32, default="single_trusted")
    published_at = models.CharField(max_length=80, blank=True, default="")
    fetched_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        unique_together = ("security", "title")
        ordering = ["-fetched_at", "-id"]
        indexes = [
            models.Index(fields=["security", "-fetched_at"]),
        ]

    def __str__(self) -> str:
        return f"{self.security.symbol}: {self.title[:60]}"
