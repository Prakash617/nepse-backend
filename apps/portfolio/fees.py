"""Official NEPSE sell transaction fee & CGT calculator (Decimal precision).

Matches frontend/src/lib/ai-simulator/nepse-fees.ts:
- Broker Commission:
  <= 50,000              : 0.36% (min Rs. 10)
  50,001 - 500,000       : 0.33%
  500,001 - 2,000,000    : 0.31%
  2,000,001 - 10,000,000 : 0.27%
  > 10,000,000           : 0.24%
- SEBON Fee: 0.015% of gross amount
- DP Charge: Rs. 25 per transaction
- Capital Gains Tax (CGT) on net profit:
  Short-term (< 365 days): 7.5%
  Long-term (>= 365 days): 5.0%
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

TWO_PLACES = Decimal("0.01")
DP_CHARGE = Decimal("25.00")
SEBON_RATE = Decimal("0.00015")
MIN_BROKER_FEE = Decimal("10.00")


def round2(value: Decimal) -> Decimal:
    return value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class SellCalculation:
    gross_amount: Decimal
    cost_basis: Decimal
    broker_fee: Decimal
    sebon_fee: Decimal
    dp_charge: Decimal
    cgt: Decimal
    total_fees: Decimal
    net_receivable: Decimal
    realized_pnl: Decimal
    realized_pnl_pct: Decimal


def calculate_broker_commission(amount: Decimal) -> Decimal:
    if amount <= 0:
        return Decimal("0.00")
    if amount > Decimal("10000000"):
        rate = Decimal("0.0024")
    elif amount > Decimal("2000000"):
        rate = Decimal("0.0027")
    elif amount > Decimal("500000"):
        rate = Decimal("0.0031")
    elif amount > Decimal("50000"):
        rate = Decimal("0.0033")
    else:
        rate = Decimal("0.0036")
    return max(MIN_BROKER_FEE, round2(amount * rate))


def calculate_sell_metrics(
    *,
    quantity: int,
    buy_price: Decimal,
    sell_price: Decimal,
    is_long_term: bool,
) -> SellCalculation:
    qty = Decimal(quantity)
    gross_amount = round2(qty * sell_price)
    cost_basis = round2(qty * buy_price)
    broker_fee = calculate_broker_commission(gross_amount)
    sebon_fee = round2(gross_amount * SEBON_RATE)
    dp_charge = DP_CHARGE
    net_before_tax = gross_amount - broker_fee - sebon_fee - dp_charge
    capital_gain = net_before_tax - cost_basis
    cgt_rate = Decimal("0.05") if is_long_term else Decimal("0.075")
    cgt = round2(capital_gain * cgt_rate) if capital_gain > 0 else Decimal("0.00")
    total_fees = round2(broker_fee + sebon_fee + dp_charge + cgt)
    net_receivable = round2(gross_amount - total_fees)
    realized_pnl = round2(net_receivable - cost_basis)
    realized_pnl_pct = (
        round2((realized_pnl / cost_basis) * Decimal("100"))
        if cost_basis > 0
        else Decimal("0.00")
    )
    return SellCalculation(
        gross_amount=gross_amount,
        cost_basis=cost_basis,
        broker_fee=broker_fee,
        sebon_fee=sebon_fee,
        dp_charge=dp_charge,
        cgt=cgt,
        total_fees=total_fees,
        net_receivable=net_receivable,
        realized_pnl=realized_pnl,
        realized_pnl_pct=realized_pnl_pct,
    )
