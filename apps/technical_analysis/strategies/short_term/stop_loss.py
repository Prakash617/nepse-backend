"""Stop-loss calculations for Short-Term Trading Strategy."""

from __future__ import annotations

from decimal import Decimal

from apps.technical_analysis.indicators import FullIndicatorSet
from apps.technical_analysis.indicators.types import Candle


def calculate_short_term_stop_loss(
    candles: list[Candle],
    indicators: FullIndicatorSet,
    entry_price: Decimal,
    *,
    atr_multiplier: float = 2.0,
    lookback_swing_bars: int = 8,
    min_stop_pct: float = 0.035,
    max_stop_pct: float = 0.075,
) -> Decimal:
    """Calculate a NEPSE-practical short-term stop-loss.

    Prevents premature noise stop-outs on NEPSE by enforcing a minimum 3.5%
    buffer below entry while capping maximum risk at 7.5%.
    """
    entry_f = float(entry_price)
    atr = indicators.volatility.atr.atr or (entry_f * 0.035)
    atr_stop = entry_f - (atr * atr_multiplier)

    recent_lows = (
        [c.low for c in candles[-lookback_swing_bars:]]
        if len(candles) >= lookback_swing_bars
        else [c.low for c in candles]
    )
    swing_low = min(recent_lows) if recent_lows else atr_stop
    buffered_swing_low = swing_low * 0.995

    # Prefer structural support below entry, but give at least ATR breathing room
    chosen_stop = min(buffered_swing_low, atr_stop)

    # Clamp strictly between [entry * (1 - max_stop_pct), entry * (1 - min_stop_pct)]
    max_permitted_stop = entry_f * (1.0 - min_stop_pct)
    min_permitted_stop = entry_f * (1.0 - max_stop_pct)
    chosen_stop = max(min_permitted_stop, min(chosen_stop, max_permitted_stop))

    return Decimal(str(round(chosen_stop, 2)))
