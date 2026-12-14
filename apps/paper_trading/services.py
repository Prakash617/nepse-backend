"""Paper trading execution engine with official NEPSE transaction fees."""

from __future__ import annotations

import logging
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.utils import timezone

from apps.paper_trading.models import (
    DEFAULT_VIRTUAL_CASH,
    PaperAccount,
    PaperOrder,
    PaperPosition,
    PaperTrade,
)
from apps.prices.models import DailyPrice, IntradayPrice
from apps.securities.models import Security

logger = logging.getLogger(__name__)

TWO_DP = Decimal("0.01")
FOUR_DP = Decimal("0.0001")
DP_CHARGE = Decimal("25.00")
SEBON_RATE = Decimal("0.00015")  # 0.015%


class PaperTradingError(ValueError):
    """Domain error raised for invalid paper trading actions."""


def _q2(val: Decimal) -> Decimal:
    return val.quantize(TWO_DP, rounding=ROUND_HALF_UP)


def _q4(val: Decimal) -> Decimal:
    return val.quantize(FOUR_DP, rounding=ROUND_HALF_UP)


def calculate_broker_commission(gross: Decimal) -> Decimal:
    """Official SEBON-regulated tiered equity broker commission (min Rs. 10)."""
    if gross <= Decimal("50000"):
        rate = Decimal("0.0036")
    elif gross <= Decimal("500000"):
        rate = Decimal("0.0033")
    elif gross <= Decimal("2000000"):
        rate = Decimal("0.0031")
    elif gross <= Decimal("10000000"):
        rate = Decimal("0.0027")
    else:
        rate = Decimal("0.0024")
    comm = _q2(gross * rate)
    return max(comm, Decimal("10.00"))


def calculate_buy_breakdown(quantity: int, price: Decimal) -> dict[str, Decimal]:
    gross = _q2(Decimal(quantity) * price)
    broker = calculate_broker_commission(gross)
    sebon = _q2(gross * SEBON_RATE)
    dp = DP_CHARGE
    total_fees = _q2(broker + sebon + dp)
    net_cost = _q2(gross + total_fees)
    return {
        "gross_amount": gross,
        "broker_commission": broker,
        "sebon_fee": sebon,
        "dp_charge": dp,
        "cgt": Decimal("0.00"),
        "total_fees": total_fees,
        "net_amount": net_cost,
    }


def calculate_sell_breakdown(
    quantity: int,
    price: Decimal,
    avg_buy_price: Decimal,
    is_long_term: bool = False,
) -> dict[str, Decimal]:
    gross = _q2(Decimal(quantity) * price)
    broker = calculate_broker_commission(gross)
    sebon = _q2(gross * SEBON_RATE)
    dp = DP_CHARGE
    pre_cgt_fees = _q2(broker + sebon + dp)
    cost_basis = _q2(Decimal(quantity) * avg_buy_price)
    pre_cgt_gain = gross - pre_cgt_fees - cost_basis
    cgt_rate = Decimal("0.05") if is_long_term else Decimal("0.075")
    cgt = _q2(pre_cgt_gain * cgt_rate) if pre_cgt_gain > 0 else Decimal("0.00")
    total_fees = _q2(pre_cgt_fees + cgt)
    net_proceeds = _q2(gross - total_fees)
    realized_pnl = _q2(net_proceeds - cost_basis)
    return {
        "gross_amount": gross,
        "broker_commission": broker,
        "sebon_fee": sebon,
        "dp_charge": dp,
        "cgt": cgt,
        "total_fees": total_fees,
        "net_amount": net_proceeds,
        "realized_pnl": realized_pnl,
    }


def get_or_create_account(user) -> PaperAccount:
    account, _ = PaperAccount.objects.get_or_create(
        user=user,
        defaults={
            "initial_cash": DEFAULT_VIRTUAL_CASH,
            "cash_balance": DEFAULT_VIRTUAL_CASH,
        },
    )
    return account


def get_latest_ltp(symbol: str) -> Decimal | None:
    """Return latest live/daily LTP for a NEPSE symbol from Postgres."""
    sym = symbol.strip().upper()
    security = Security.objects.filter(symbol__iexact=sym).first()
    if not security:
        return None

    latest_intraday = (
        IntradayPrice.objects.filter(security=security, ltp__isnull=False)
        .order_by("-timestamp")
        .values_list("ltp", flat=True)
        .first()
    )
    latest_daily = (
        DailyPrice.objects.filter(security=security)
        .order_by("-trading_date")
        .values("ltp", "close", "trading_date")
        .first()
    )
    if latest_intraday and latest_intraday > 0:
        return _q4(Decimal(latest_intraday))
    if latest_daily:
        val = latest_daily.get("ltp") or latest_daily.get("close")
        if val and val > 0:
            return _q4(Decimal(val))
    return None


def get_latest_prices_map(symbols: list[str]) -> dict[str, Decimal]:
    """Batch-fetch latest LTPs for a list of symbols."""
    cleaned = [s.strip().upper() for s in symbols if s]
    if not cleaned:
        return {}
    sec_map = {
        s.symbol.upper(): s.id
        for s in Security.objects.filter(symbol__in=cleaned)
    }
    if not sec_map:
        return {}

    prices: dict[str, Decimal] = {}
    id_to_sym = {v: k for k, v in sec_map.items()}

    # Latest daily prices first
    for row in (
        DailyPrice.objects.filter(security_id__in=sec_map.values())
        .order_by("security_id", "-trading_date")
        .distinct("security_id")
        .values("security_id", "ltp", "close")
    ):
        val = row.get("ltp") or row.get("close")
        if val and val > 0:
            prices[id_to_sym[row["security_id"]]] = _q4(Decimal(val))

    # Override with fresher intraday LTP where available
    for row in (
        IntradayPrice.objects.filter(security_id__in=sec_map.values(), ltp__isnull=False)
        .order_by("security_id", "-timestamp")
        .distinct("security_id")
        .values("security_id", "ltp")
    ):
        val = row.get("ltp")
        if val and val > 0:
            prices[id_to_sym[row["security_id"]]] = _q4(Decimal(val))

    return prices


@transaction.atomic
def execute_order(order: PaperOrder, fill_price: Decimal) -> PaperTrade:
    """Atomically execute a paper BUY or SELL order at fill_price."""
    account = PaperAccount.objects.select_for_update().get(pk=order.account_id)
    price = _q4(fill_price)
    sym = order.symbol.upper()

    if order.side == PaperOrder.Side.BUY:
        fees = calculate_buy_breakdown(order.quantity, price)
        if account.cash_balance < fees["net_amount"]:
            raise PaperTradingError(
                f"Insufficient virtual cash. Need Rs. {fees['net_amount']:,.2f}, "
                f"available Rs. {account.cash_balance:,.2f}."
            )
        account.cash_balance = _q2(account.cash_balance - fees["net_amount"])
        account.total_fees_paid = _q2(account.total_fees_paid + fees["total_fees"])
        account.save(update_fields=["cash_balance", "total_fees_paid", "updated_at"])

        pos = PaperPosition.objects.select_for_update().filter(account=account, symbol=sym).first()
        # Include buy fees in effective WACC per share
        effective_unit_cost = _q4(fees["net_amount"] / Decimal(order.quantity))
        if pos:
            total_qty = pos.quantity + order.quantity
            total_cost = (Decimal(pos.quantity) * pos.avg_buy_price) + fees["net_amount"]
            pos.quantity = total_qty
            pos.avg_buy_price = _q4(total_cost / Decimal(total_qty))
            pos.save(update_fields=["quantity", "avg_buy_price", "updated_at"])
        else:
            PaperPosition.objects.create(
                account=account,
                symbol=sym,
                quantity=order.quantity,
                avg_buy_price=effective_unit_cost,
            )

        trade = PaperTrade.objects.create(
            account=account,
            order=order,
            symbol=sym,
            side=PaperOrder.Side.BUY,
            quantity=order.quantity,
            price=price,
            gross_amount=fees["gross_amount"],
            broker_commission=fees["broker_commission"],
            sebon_fee=fees["sebon_fee"],
            dp_charge=fees["dp_charge"],
            cgt=Decimal("0.00"),
            total_fees=fees["total_fees"],
            net_amount=fees["net_amount"],
            realized_pnl=Decimal("0.00"),
        )
    else:
        pos = PaperPosition.objects.select_for_update().filter(account=account, symbol=sym).first()
        if not pos or pos.quantity < order.quantity:
            avail = pos.quantity if pos else 0
            raise PaperTradingError(
                f"Insufficient shares of {sym}. Trying to sell {order.quantity}, holding {avail}."
            )
        held_days = (timezone.now() - pos.first_bought_at).days
        fees = calculate_sell_breakdown(
            order.quantity,
            price,
            pos.avg_buy_price,
            is_long_term=(held_days >= 365),
        )
        account.cash_balance = _q2(account.cash_balance + fees["net_amount"])
        account.realized_pnl = _q2(account.realized_pnl + fees["realized_pnl"])
        account.total_fees_paid = _q2(account.total_fees_paid + fees["total_fees"])
        account.save(update_fields=["cash_balance", "realized_pnl", "total_fees_paid", "updated_at"])

        remaining = pos.quantity - order.quantity
        if remaining == 0:
            pos.delete()
        else:
            pos.quantity = remaining
            pos.save(update_fields=["quantity", "updated_at"])

        trade = PaperTrade.objects.create(
            account=account,
            order=order,
            symbol=sym,
            side=PaperOrder.Side.SELL,
            quantity=order.quantity,
            price=price,
            gross_amount=fees["gross_amount"],
            broker_commission=fees["broker_commission"],
            sebon_fee=fees["sebon_fee"],
            dp_charge=fees["dp_charge"],
            cgt=fees["cgt"],
            total_fees=fees["total_fees"],
            net_amount=fees["net_amount"],
            realized_pnl=fees["realized_pnl"],
        )

    order.executed_price = price
    order.status = PaperOrder.Status.FILLED
    order.executed_at = timezone.now()
    order.save(update_fields=["executed_price", "status", "executed_at"])
    return trade


@transaction.atomic
def place_order(
    user,
    symbol: str,
    side: str,
    order_type: str,
    quantity: int,
    limit_price: Decimal | None = None,
    notes: str = "",
) -> tuple[PaperOrder, PaperTrade | None]:
    """Validate and place a Market or Limit paper order."""
    account = get_or_create_account(user)
    sym = symbol.strip().upper()
    side = side.upper()
    order_type = order_type.upper()

    if quantity <= 0:
        raise PaperTradingError("Quantity must be at least 1 kitta.")

    if not Security.objects.filter(symbol__iexact=sym).exists():
        raise PaperTradingError(f"Unknown NEPSE symbol '{sym}'.")

    ltp = get_latest_ltp(sym)
    if ltp is None:
        raise PaperTradingError(f"No live or recent market price found for '{sym}'.")

    if order_type == PaperOrder.OrderType.LIMIT:
        if limit_price is None or limit_price <= 0:
            raise PaperTradingError("Limit orders require a positive limit_price.")
        limit_price = _q4(limit_price)

    # Pre-check balance/shares for pending limit orders
    check_price = limit_price if (order_type == PaperOrder.OrderType.LIMIT and limit_price) else ltp
    if side == PaperOrder.Side.BUY:
        est = calculate_buy_breakdown(quantity, check_price)
        if account.cash_balance < est["net_amount"]:
            raise PaperTradingError(
                f"Insufficient virtual cash. Estimated cost Rs. {est['net_amount']:,.2f}, "
                f"available Rs. {account.cash_balance:,.2f}."
            )
    else:
        pos = PaperPosition.objects.filter(account=account, symbol=sym).first()
        avail = pos.quantity if pos else 0
        if avail < quantity:
            raise PaperTradingError(
                f"Insufficient shares of {sym}. Trying to sell {quantity}, holding {avail}."
            )

    order = PaperOrder.objects.create(
        account=account,
        symbol=sym,
        side=side,
        order_type=order_type,
        quantity=quantity,
        limit_price=limit_price,
        status=PaperOrder.Status.PENDING,
        notes=notes,
    )

    should_fill_now = (
        order_type == PaperOrder.OrderType.MARKET
        or (side == PaperOrder.Side.BUY and limit_price is not None and limit_price >= ltp)
        or (side == PaperOrder.Side.SELL and limit_price is not None and limit_price <= ltp)
    )
    if should_fill_now:
        trade = execute_order(order, ltp)
        return order, trade

    return order, None


@transaction.atomic
def cancel_order(user, order_id: int) -> PaperOrder:
    account = get_or_create_account(user)
    order = PaperOrder.objects.select_for_update().filter(pk=order_id, account=account).first()
    if not order:
        raise PaperTradingError("Order not found.")
    if order.status != PaperOrder.Status.PENDING:
        raise PaperTradingError(f"Cannot cancel order with status '{order.status}'.")
    order.status = PaperOrder.Status.CANCELLED
    order.save(update_fields=["status"])
    return order


@transaction.atomic
def reset_account(user, starting_cash: Decimal = DEFAULT_VIRTUAL_CASH) -> PaperAccount:
    account = get_or_create_account(user)
    account.positions.all().delete()
    account.orders.all().delete()
    account.trades.all().delete()
    cash = _q2(starting_cash)
    account.initial_cash = cash
    account.cash_balance = cash
    account.realized_pnl = Decimal("0.00")
    account.total_fees_paid = Decimal("0.00")
    account.save(
        update_fields=["initial_cash", "cash_balance", "realized_pnl", "total_fees_paid", "updated_at"]
    )
    return account


def process_pending_limit_orders() -> dict[str, int]:
    """Evaluate all PENDING limit orders against latest LTP and fill triggered ones."""
    pending = list(
        PaperOrder.objects.filter(
            status=PaperOrder.Status.PENDING,
            order_type=PaperOrder.OrderType.LIMIT,
            limit_price__isnull=False,
        ).select_related("account")
    )
    if not pending:
        return {"checked": 0, "filled": 0, "rejected": 0}

    prices = get_latest_prices_map([o.symbol for o in pending])
    filled = 0
    rejected = 0
    for order in pending:
        ltp = prices.get(order.symbol.upper())
        if ltp is None or order.limit_price is None:
            continue
        triggered = (
            (order.side == PaperOrder.Side.BUY and ltp <= order.limit_price)
            or (order.side == PaperOrder.Side.SELL and ltp >= order.limit_price)
        )
        if not triggered:
            continue
        try:
            execute_order(order, ltp)
            filled += 1
        except PaperTradingError as exc:
            order.status = PaperOrder.Status.REJECTED
            order.notes = f"{order.notes} [Auto-rejected: {exc}]".strip()
            order.save(update_fields=["status", "notes"])
            rejected += 1
            logger.info("Auto-rejected paper order %s: %s", order.id, exc)

    return {"checked": len(pending), "filled": filled, "rejected": rejected}
