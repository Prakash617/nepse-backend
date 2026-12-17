"""Stop-loss calculations for Swing Trading Strategy."""

from __future__ import annotations

from decimal import Decimal

from apps.technical_analysis.indicators import FullIndicatorSet
from apps.technical_analysis.indicators.types import Candle


def calculate_swing_stop_loss(
    candles: list[Candle],
    indicators: FullIndicatorSet,
    entry_price: Decimal,
    *,
    atr_multiplier: float = 2.2,
    lookback_swing_bars: int = 20,
    min_stop_pct: float = 0.05,
    max_stop_pct: float = 0.10,
) -> Decimal:
    """Calculate a NEPSE-practical swing stop-loss.

    Enforces a 5.0% minimum buffer below entry (capped at 10.0% max risk)
    so normal NEPSE multi-day swings don't trigger false stop-outs.
    """
    entry_f = float(entry_price)
    atr = indicators.volatility.atr.atr or (entry_f * 0.04)
    atr_stop = entry_f - (atr * atr_multiplier)

    recent_lows = (
        [c.low for c in candles[-lookback_swing_bars:]]
        if len(candles) >= lookback_swing_bars
        else [c.low for c in candles]
    )
    swing_low = min(recent_lows) if recent_lows else atr_stop
    buffered_swing_low = swing_low * 0.995

    chosen_stop = min(buffered_swing_low, atr_stop)

    max_permitted_stop = entry_f * (1.0 - min_stop_pct)
    min_permitted_stop = entry_f * (1.0 - max_stop_pct)
    chosen_stop = max(min_permitted_stop, min(chosen_stop, max_permitted_stop))

    return Decimal(str(round(chosen_stop, 2)))
