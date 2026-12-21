"""Liquidity-sweep (stop-hunt) reversal strategy on closed candles."""
from __future__ import annotations

from ..multi_timeframe_models import Direction
from .base import (
    Pattern, PriceZone, StrategyCategory, StrategyContext, StrategyResult, neutral_result,
)

NAME = "liquidity_sweep"
CATEGORY = StrategyCategory.REVERSAL


def evaluate(context: StrategyContext) -> StrategyResult:
    item, close, atr = context.item, context.close, context.atr
    closed = context.closed
    lookback = context.config.sweep_lookback
    if not context.fresh or close is None or atr is None or atr <= 0 or len(closed) < lookback + 3:
        return neutral_result(NAME, CATEGORY, "Decision timeframe is stale or history is insufficient.", item.freshness.value)
    volumes = [c.tick_volume for c in closed[-lookback - 1:-1]]
    average_volume = sum(volumes) / len(volumes) if volumes else 0.0
    max_age = min(context.config.sweep_max_age_bars, len(closed) - 1)
    for offset in range(1, max_age + 1):
        index = len(closed) - offset
        bar = closed[index]
        prior = closed[max(0, index - lookback):index]
        if len(prior) < 3:
            continue
        prior_low = min(c.low for c in prior)
        prior_high = max(c.high for c in prior)
        if bar.low < prior_low and bar.close > prior_low and bar.close > bar.open:
            direction = Direction.BULLISH
            pattern = Pattern.LIQUIDITY_SWEEP
            zone_low = prior_low - atr * 0.2
            zone_high = prior_low + atr * 0.2
            stop = bar.low - atr * context.config.atr_buffer
            sweep_extreme = bar.low
            invalidation = f"Close below the sweep low {sweep_extreme:g} invalidates the bullish reversal."
        elif bar.high > prior_high and bar.close < prior_high and bar.close < bar.open:
            direction = Direction.BEARISH
            pattern = Pattern.LIQUIDITY_SWEEP
            zone_low = prior_high - atr * 0.2
            zone_high = prior_high + atr * 0.2
            stop = bar.high + atr * context.config.atr_buffer
            sweep_extreme = bar.high
            invalidation = f"Close above the sweep high {sweep_extreme:g} invalidates the bearish reversal."
        else:
            continue
        confidence = 0.5
        supporting = [f"liquidity_sweep_at_{sweep_extreme:g}"]
        contradicting: tuple[str, ...] = ()
        if bar.tick_volume and average_volume > 0 and bar.tick_volume >= average_volume:
            confidence += 0.08
            supporting.append("sweep_volume_above_average")
        if direction is Direction.BULLISH and close > prior_low:
            confidence += 0.07
        if direction is Direction.BEARISH and close < prior_high:
            confidence += 0.07
        if context.higher_timeframe_direction is direction:
            confidence += 0.1
        elif context.higher_timeframe_direction in (Direction.BULLISH, Direction.BEARISH):
            confidence -= 0.12
            contradicting += ("higher_timeframe_bias=OPPOSITE",)
        if item.momentum.value == ("NEGATIVE" if direction is Direction.BULLISH else "POSITIVE"):
            confidence -= 0.05
        confidence = max(0.0, min(1.0, round(confidence, 3)))
        if confidence < context.config.min_confidence:
            return neutral_result(NAME, CATEGORY, "Liquidity-sweep evidence is below the configured confidence minimum.", item.freshness.value)
        return StrategyResult(
            strategy=NAME, category=CATEGORY, direction=direction, pattern=pattern,
            applicable=confidence >= context.config.min_confidence, confidence=confidence,
            freshness=item.freshness.value,
            entry_zones=(PriceZone(round(zone_low, 5), round(zone_high, 5), "SWEEP_RECLAIM",
                                   f"Reclaim zone around {prior_low if direction is Direction.BULLISH else prior_high:g}"),),
            stop_level=round(stop, 5),
            entry_conditions="Entry after price reclaims the swept level and holds it on a closed candle.",
            invalidation=invalidation, supporting=tuple(supporting), contradicting=contradicting,
            explanation=f"Liquidity sweep {direction.value.lower()} at {sweep_extreme:g} "
                        f"{offset} bar(s) ago; price closed back inside the prior range.",
        )
    return neutral_result(NAME, CATEGORY, "No recent wick sweep with a close back inside the prior range.",
                          item.freshness.value)
