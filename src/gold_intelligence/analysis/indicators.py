"""Causal EMA, Wilder RSI, and Wilder ATR calculations.

All results align with input candle positions. Warm-up values are ``None``; no
backfilling, price fabrication, or future observations are used.
"""
from __future__ import annotations

import math
from collections.abc import Sequence

from gold_intelligence.market_data.models import Candle

from .models import IndicatorSeries


def _validate(candles: Sequence[Candle], period: int) -> None:
    if period < 1:
        raise ValueError("period must be positive")
    previous = None
    for candle in candles:
        if not isinstance(candle, Candle):
            raise TypeError("indicators require normalized Candle values")
        if not all(math.isfinite(v) for v in (candle.open, candle.high, candle.low, candle.close)):
            raise ValueError("candle contains a non-finite OHLC value")
        if previous is not None:
            if candle.symbol != previous.symbol or candle.timeframe != previous.timeframe or candle.provider != previous.provider:
                raise ValueError("indicator input must have one symbol, timeframe, and provider")
            if candle.timestamp <= previous.timestamp:
                raise ValueError("candles must be strictly chronological without duplicate timestamps")
        previous = candle


def calculate_ema(candles: Sequence[Candle], period: int) -> IndicatorSeries:
    """Return EMA with alpha=2/(period+1), seeded by the first-period SMA.

    The first value is available at index ``period - 1``. Subsequent values use
    only the preceding EMA and current candle close.
    """
    _validate(candles, period)
    values: list[float | None] = [None] * len(candles)
    if len(candles) >= period:
        seed = sum(c.close for c in candles[:period]) / period
        values[period - 1] = seed
        alpha = 2.0 / (period + 1)
        prior = seed
        for index in range(period, len(candles)):
            prior = alpha * candles[index].close + (1.0 - alpha) * prior
            values[index] = prior
    return IndicatorSeries(f"EMA{period}", period, tuple(values))


def calculate_rsi(candles: Sequence[Candle], period: int = 14) -> IndicatorSeries:
    """Return RSI using Wilder's smoothed average gains/losses.

    First output is at index ``period`` after ``period`` close-to-close changes.
    Flat movement maps to 50; gain-only to 100; loss-only to 0.
    """
    _validate(candles, period)
    values: list[float | None] = [None] * len(candles)
    if len(candles) <= period:
        return IndicatorSeries(f"RSI{period}", period, tuple(values))
    gains: list[float] = []
    losses: list[float] = []
    for prev, current in zip(candles, candles[1:]):
        change = current.close - prev.close
        gains.append(max(change, 0.0))
        losses.append(max(-change, 0.0))
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    def value(gain: float, loss: float) -> float:
        if gain == 0.0 and loss == 0.0:
            return 50.0
        if loss == 0.0:
            return 100.0
        if gain == 0.0:
            return 0.0
        relative_strength = gain / loss
        return 100.0 - 100.0 / (1.0 + relative_strength)

    values[period] = value(avg_gain, avg_loss)
    for index in range(period + 1, len(candles)):
        change_index = index - 1
        avg_gain = ((period - 1) * avg_gain + gains[change_index]) / period
        avg_loss = ((period - 1) * avg_loss + losses[change_index]) / period
        values[index] = value(avg_gain, avg_loss)
    return IndicatorSeries(f"RSI{period}", period, tuple(values))


def calculate_atr(candles: Sequence[Candle], period: int = 14) -> IndicatorSeries:
    """Return ATR using True Range and Wilder smoothing.

    The first candle has no previous close and therefore no True Range. The
    first ATR appears at index ``period`` after ``period`` valid ranges.
    """
    _validate(candles, period)
    values: list[float | None] = [None] * len(candles)
    if len(candles) <= period:
        return IndicatorSeries(f"ATR{period}", period, tuple(values))
    true_ranges: list[float] = []
    for index in range(1, len(candles)):
        current, previous = candles[index], candles[index - 1]
        true_ranges.append(max(
            current.high - current.low,
            abs(current.high - previous.close),
            abs(current.low - previous.close),
        ))
    atr = sum(true_ranges[:period]) / period
    values[period] = atr
    for index in range(period + 1, len(candles)):
        tr = true_ranges[index - 1]
        atr = ((period - 1) * atr + tr) / period
        values[index] = atr
    return IndicatorSeries(f"ATR{period}", period, tuple(values))
