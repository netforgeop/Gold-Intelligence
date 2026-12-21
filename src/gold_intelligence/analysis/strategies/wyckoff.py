"""Mechanical Wyckoff range spring/upthrust strategy with tick-volume check."""
from __future__ import annotations

from ..multi_timeframe_models import Direction
from .base import (
    Pattern, PriceZone, StrategyCategory, StrategyContext, StrategyResult, neutral_result,
)

NAME = "wyckoff"
CATEGORY = StrategyCategory.WYCKOFF


def evaluate(context: StrategyContext) -> StrategyResult:
    item, close, atr = context.item, context.close, context.atr
    closed = context.closed
    config = context.config
    window_size = config.range_lookback
    if not context.fresh or close is None or atr is None or atr <= 0 or len(closed) < window_size + 4:
        return neutral_result(NAME, CATEGORY, "Decision timeframe is stale or history is insufficient.", item.freshness.value)
    recent = closed[-3:]
    window = closed[-(window_size + 3):-3]
    if len(window) < 5:
        return neutral_result(NAME, CATEGORY, "Range window is incomplete.", item.freshness.value)
    try:
        avg_atr = sum(c.high - c.low for c in window[-config.atr_period:]) / max(1, min(len(window), config.atr_period))
    except ZeroDivisionError:
        avg_atr = 0.0
    range_high = max(c.high for c in window)
    range_low = min(c.low for c in window)
    width = range_high - range_low
    if width < config.range_min_width_atr * atr or width > config.range_max_width_atr * atr:
        return neutral_result(NAME, CATEGORY, "No tradable trading range is established.", item.freshness.value)
    closes = [c.close for c in window]
    path = sum(abs(b - a) for a, b in zip(closes, closes[1:]))
    efficiency = abs(closes[-1] - closes[0]) / path if path > 0 else 0.0
    if efficiency > config.range_max_efficiency:
        return neutral_result(NAME, CATEGORY, "Range window is too directional (efficiency too high).", item.freshness.value)
    average_volume = sum(c.tick_volume for c in window) / len(window)
    for bar in reversed(recent):
        if bar.low < range_low and bar.close > range_low and bar.close > bar.open:
            direction = Direction.BULLISH
            pattern = Pattern.SPRING
            stop = bar.low - atr * config.atr_buffer
            zone_low = range_low - atr * 0.1
            zone_high = range_low + atr * 0.25
            verdict = "Spring below range support reclaimed inside the range"
            invalidation = f"Close below the spring low {bar.low:g} invalidates the accumulation premise."
        elif bar.high > range_high and bar.close < range_high and bar.close < bar.open:
            direction = Direction.BEARISH
            pattern = Pattern.UPTHRUST
            stop = bar.high + atr * config.atr_buffer
            zone_low = range_high - atr * 0.25
            zone_high = range_high + atr * 0.1
            verdict = "Upthrust above range resistance rejected back inside the range"
            invalidation = f"Close above the upthrust high {bar.high:g} invalidates the distribution premise."
        else:
            continue
        if direction is Direction.BULLISH and close <= range_low:
            continue
        if direction is Direction.BEARISH and close >= range_high:
            continue
        confidence = 0.45
        supporting = [f"range={range_low:g}-{range_high:g}", f"range_efficiency={efficiency:.2f}",
                      f"{pattern.value.lower()}_bar={bar.timestamp.isoformat()}"]
        contradicting: tuple[str, ...] = ()
        if average_volume > 0 and bar.tick_volume:
            if bar.tick_volume <= average_volume:
                confidence += 0.08
                supporting.append("sweep_volume_at_or_below_average")
            if bar.tick_volume >= average_volume * config.range_max_volume_expansion:
                confidence -= 0.05
        if context.higher_timeframe_direction is direction:
            confidence += 0.08
        elif context.higher_timeframe_direction in (Direction.BULLISH, Direction.BEARISH):
            confidence -= 0.1
            contradicting += ("higher_timeframe_bias=OPPOSITE",)
        confidence = max(0.0, min(1.0, round(confidence, 3)))
        if confidence < config.min_confidence:
            return neutral_result(NAME, CATEGORY, "Wyckoff evidence is below the configured confidence minimum.", item.freshness.value)
        return StrategyResult(
            strategy=NAME, category=CATEGORY, direction=direction, pattern=pattern,
            applicable=confidence >= config.min_confidence, confidence=confidence,
            freshness=item.freshness.value,
            entry_zones=(PriceZone(round(zone_low, 5), round(zone_high, 5), "WYCKOFF_RECLAIM",
                                   f"Reclaim edge {range_low if direction is Direction.BULLISH else range_high:g}"),),
            stop_level=round(stop, 5),
            entry_conditions="Entry after the sweep candle closes back in the range and a later candle holds the reclaimed edge.",
            invalidation=invalidation, supporting=tuple(supporting), contradicting=contradicting,
            explanation=f"{verdict}; range {range_low:g}-{range_high:g} ({width / atr:.2f} ATR wide).",
        )
    return neutral_result(NAME, CATEGORY, "No spring/upthrust with a close back inside the trading range.",
                          item.freshness.value)
