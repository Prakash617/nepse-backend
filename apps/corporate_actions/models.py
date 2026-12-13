"""Corporate actions models.

Dividend, bonus share, book closure, AGM, right share, auction, and lock-in expiry data.
"""

from django.db import models


class Dividend(models.Model):
    """Dividend record for a listed security."""

    class Status(models.TextChoices):
        PROPOSED = "proposed", "Proposed"
        APPROVED = "approved", "Approved (AGM)"
        BOOK_CLOSED = "book_closed", "Book Closed"
        DISTRIBUTED = "distributed", "Distributed"

    security = models.ForeignKey(
        "securities.Security",
        on_delete=models.CASCADE,
        related_name="dividends",
        help_text="The security this dividend belongs to.",
    )
    fiscal_year = models.CharField(
        max_length=20,
        help_text="Fiscal year (e.g., '2081/82').",
    )
    dividend_per_share = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Cash dividend percent / amount per share.",
    )
    bonus_shares = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Bonus share percentage.",
    )
    announcement_date = models.DateField(
        null=True,
        blank=True,
        help_text="Date the dividend/bonus was announced.",
    )
    book_close_date = models.DateField(
        null=True,
        blank=True,
        db_index=True,
        help_text="Book closure date (last eligible trading day is the session prior).",
    )
    agm_date = models.DateField(
        null=True,
        blank=True,
        help_text="Annual/Special General Meeting date.",
    )
    payout_date = models.DateField(
        null=True,
        blank=True,
        help_text="Date cash/bonus dividend was distributed.",
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PROPOSED,
        help_text="Lifecycle status of the dividend.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-fiscal_year"]
        verbose_name = "Dividend"
        verbose_name_plural = "Dividends"

    def __str__(self) -> str:
        return f"{self.security.symbol} - {self.fiscal_year}"


class BonusShare(models.Model):
    """Bonus share record for a listed security."""

    security = models.ForeignKey(
        "securities.Security",
        on_delete=models.CASCADE,
        related_name="bonus_shares",
        help_text="The security this bonus share belongs to.",
    )
    fiscal_year = models.CharField(
        max_length=20,
        help_text="Fiscal year (e.g., '2081/82').",
    )
    bonus_ratio = models.CharField(
        max_length=20,
        blank=True,
        default="",
        help_text="Bonus ratio (e.g., '1:1', '10%').",
    )
    announcement_date = models.DateField(
        null=True,
        blank=True,
        help_text="Date the bonus was announced.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-fiscal_year"]
        verbose_name = "Bonus Share"
        verbose_name_plural = "Bonus Shares"

    def __str__(self) -> str:
        return f"{self.security.symbol} - {self.fiscal_year} ({self.bonus_ratio})"


class CorporateEvent(models.Model):
    """Unified corporate action calendar event (Book Close, AGM, Right Share, Auction, Lock-in Expiry)."""

    class EventType(models.TextChoices):
        BOOK_CLOSE = "book_close", "Book Closure"
        AGM = "agm", "AGM / SGM"
        RIGHT_SHARE = "right_share", "Right Share"
        AUCTION = "auction", "Share Auction"
        LOCKIN_EXPIRY = "lockin_expiry", "Lock-in Expiry"
        IPO_FPO = "ipo_fpo", "IPO / FPO"

    security = models.ForeignKey(
        "securities.Security",
        on_delete=models.CASCADE,
        related_name="corporate_events",
    )
    event_type = models.CharField(
        max_length=24,
        choices=EventType.choices,
        db_index=True,
    )
    title = models.CharField(max_length=200)
    fiscal_year = models.CharField(max_length=20, blank=True, default="")
    ratio_or_percent = models.CharField(max_length=64, blank=True, default="")
    book_close_date = models.DateField(null=True, blank=True, db_index=True)
    open_date = models.DateField(null=True, blank=True)
    close_date = models.DateField(null=True, blank=True)
    event_date = models.DateField(
        null=True,
        blank=True,
        db_index=True,
        help_text="Primary date used for sorting and countdown (book_close_date / agm / lockin expiry / close_date).",
    )
    units = models.BigIntegerField(
        null=True,
        blank=True,
        help_text="Share units affected (e.g., promoter/local shares unlocking on lock-in expiry).",
    )
    source_url = models.URLField(blank=True, default="")
    notes = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["event_date", "-created_at"]
        verbose_name = "Corporate Event"
        verbose_name_plural = "Corporate Events"

    def save(self, *args, **kwargs):
        if not self.event_date:
            self.event_date = self.book_close_date or self.close_date or self.open_date
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.security.symbol} - {self.get_event_type_display()} ({self.event_date})"
