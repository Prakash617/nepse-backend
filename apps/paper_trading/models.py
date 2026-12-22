"""Paper Trading (Virtual Trading) models for practicing NEPSE trades."""

from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models

DEFAULT_VIRTUAL_CASH = Decimal("1000000.00")


class PaperAccount(models.Model):
    """Virtual trading wallet for a user (default Rs. 10,00,000)."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="paper_account",
    )
    initial_cash = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        default=DEFAULT_VIRTUAL_CASH,
    )
    cash_balance = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        default=DEFAULT_VIRTUAL_CASH,
    )
    realized_pnl = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    total_fees_paid = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Paper Account"
        verbose_name_plural = "Paper Accounts"

    def __str__(self) -> str:
        return f"{self.user.username} PaperAccount (Cash: Rs. {self.cash_balance})"


class PaperPosition(models.Model):
    """An open virtual stock holding in a user's paper account."""

    account = models.ForeignKey(
        PaperAccount,
        on_delete=models.CASCADE,
        related_name="positions",
    )
    symbol = models.CharField(max_length=20, db_index=True)
    quantity = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    avg_buy_price = models.DecimalField(
        max_digits=14,
        decimal_places=4,
        validators=[MinValueValidator(Decimal("0.0001"))],
    )
    first_bought_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("account", "symbol")
        ordering = ["symbol"]

    def save(self, *args, **kwargs):
        if self.symbol:
            self.symbol = self.symbol.strip().upper()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.account.user.username} - {self.symbol} ({self.quantity} @ {self.avg_buy_price})"


class PaperOrder(models.Model):
    """A BUY or SELL order (Market or Limit) placed in paper trading."""

    class Side(models.TextChoices):
        BUY = "BUY", "Buy"
        SELL = "SELL", "Sell"

    class OrderType(models.TextChoices):
        MARKET = "MARKET", "Market"
        LIMIT = "LIMIT", "Limit"

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        FILLED = "FILLED", "Filled"
        CANCELLED = "CANCELLED", "Cancelled"
        REJECTED = "REJECTED", "Rejected"

    account = models.ForeignKey(
        PaperAccount,
        on_delete=models.CASCADE,
        related_name="orders",
    )
    symbol = models.CharField(max_length=20, db_index=True)
    side = models.CharField(max_length=4, choices=Side.choices)
    order_type = models.CharField(max_length=10, choices=OrderType.choices, default=OrderType.MARKET)
    quantity = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    limit_price = models.DecimalField(
        max_digits=14,
        decimal_places=4,
        null=True,
        blank=True,
    )
    executed_price = models.DecimalField(
        max_digits=14,
        decimal_places=4,
        null=True,
        blank=True,
    )
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING, db_index=True)
    notes = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    executed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["account", "status"]),
            models.Index(fields=["status", "order_type"]),
        ]

    def save(self, *args, **kwargs):
        if self.symbol:
            self.symbol = self.symbol.strip().upper()
        super().save(*args, **kwargs)


class PaperTrade(models.Model):
    """Executed virtual trade ledger with official NEPSE fees and realized P&L."""

    account = models.ForeignKey(
        PaperAccount,
        on_delete=models.CASCADE,
        related_name="trades",
    )
    order = models.ForeignKey(
        PaperOrder,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="trades",
    )
    symbol = models.CharField(max_length=20, db_index=True)
    side = models.CharField(max_length=4, choices=PaperOrder.Side.choices)
    quantity = models.PositiveIntegerField()
    price = models.DecimalField(max_digits=14, decimal_places=4)
    gross_amount = models.DecimalField(max_digits=16, decimal_places=2)
    broker_commission = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    sebon_fee = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    dp_charge = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("25.00"))
    cgt = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    total_fees = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    net_amount = models.DecimalField(max_digits=16, decimal_places=2)
    realized_pnl = models.DecimalField(max_digits=16, decimal_places=2, default=Decimal("0.00"))
    executed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-executed_at"]


class AiFundAccount(models.Model):
    """Standalone autonomous AI-managed NEPSE paper trading fund (isolated from user accounts)."""

    name = models.CharField(max_length=80, unique=True, default="NEPSE AI Alpha Fund")
    is_enabled = models.BooleanField(default=True, help_text="Whether daily scheduled AI trading is active.")
    use_llm = models.BooleanField(
        default=False,
        help_text="Optional: use separate AI_FUND_API_KEY LLM advisor (max 1 call/day). Default False = 0-token Quant Engine.",
    )
    initial_cash = models.DecimalField(max_digits=16, decimal_places=2, default=DEFAULT_VIRTUAL_CASH)
    cash_balance = models.DecimalField(max_digits=16, decimal_places=2, default=DEFAULT_VIRTUAL_CASH)
    realized_pnl = models.DecimalField(max_digits=16, decimal_places=2, default=Decimal("0.00"))
    total_fees_paid = models.DecimalField(max_digits=16, decimal_places=2, default=Decimal("0.00"))
    max_positions = models.PositiveSmallIntegerField(default=6)
    stop_loss_pct = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("12.00"))
    take_profit_pct = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("22.00"))
    trailing_stop_pct = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("5.00"))
    last_run_at = models.DateTimeField(null=True, blank=True)
    last_summary = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "AI Fund Account"

    def __str__(self) -> str:
        return f"{self.name} (Cash: Rs. {self.cash_balance})"


class AiFundPosition(models.Model):
    """Open stock holding managed autonomously by the AI Fund."""

    fund = models.ForeignKey(AiFundAccount, on_delete=models.CASCADE, related_name="positions")
    symbol = models.CharField(max_length=20, db_index=True)
    quantity = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    avg_buy_price = models.DecimalField(max_digits=14, decimal_places=4)
    highest_price = models.DecimalField(max_digits=14, decimal_places=4)
    entry_reason = models.TextField(blank=True, default="")
    bought_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("fund", "symbol")
        ordering = ["symbol"]


class AiFundTrade(models.Model):
    """Executed autonomous AI trade with official NEPSE fees and decision rationale."""

    fund = models.ForeignKey(AiFundAccount, on_delete=models.CASCADE, related_name="trades")
    symbol = models.CharField(max_length=20, db_index=True)
    side = models.CharField(max_length=4, choices=PaperOrder.Side.choices)
    quantity = models.PositiveIntegerField()
    price = models.DecimalField(max_digits=14, decimal_places=4)
    gross_amount = models.DecimalField(max_digits=16, decimal_places=2)
    total_fees = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    net_amount = models.DecimalField(max_digits=16, decimal_places=2)
    realized_pnl = models.DecimalField(max_digits=16, decimal_places=2, null=True, blank=True)
    decision_source = models.CharField(max_length=16, default="quant")
    rationale = models.TextField(blank=True, default="")
    executed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-executed_at"]


class AiFundRunLog(models.Model):
    """Audit log for each daily or manual AI Fund decision cycle."""

    fund = models.ForeignKey(AiFundAccount, on_delete=models.CASCADE, related_name="run_logs")
    trigger = models.CharField(max_length=16, default="manual")
    decision_source = models.CharField(max_length=16, default="quant")
    buys_count = models.PositiveSmallIntegerField(default=0)
    sells_count = models.PositiveSmallIntegerField(default=0)
    equity_value = models.DecimalField(max_digits=16, decimal_places=2, default=Decimal("0.00"))
    cash_balance = models.DecimalField(max_digits=16, decimal_places=2, default=Decimal("0.00"))
    tokens_used = models.PositiveIntegerField(default=0)
    summary = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
