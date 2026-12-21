"""Range mean-reversion strategy for range-bound and low-volatility regimes."""
from __future__ import annotations

from ..multi_timeframe_models import Direction
from ..regime import Regime
from .base import (
    Pattern, PriceZone, StrategyCategory, StrategyContext, StrategyResult, neutral_result,
)

NAME = "mean_reversion"
CATEGORY = StrategyCategory.MEAN_REVERSION


def evaluate(context: StrategyContext) -> StrategyResult:
    item, close, atr, rsi = context.item, context.close, context.atr, context.item.rsi
    levels = item.levels
    if not context.fresh or close is None or atr is None or atr <= 0 or rsi is None or levels is None:
        return neutral_result(NAME, CATEGORY, "Decision timeframe is stale or lacks indicators/levels.", item.freshness.value)
    regime = context.regime
    if regime.primary not in (Regime.RANGE, Regime.FALSE_BREAKOUT) and regime.volatility.value not in ("LOW", "NORMAL"):
        return neutral_result(NAME, CATEGORY, "Mean reversion applies only in a range or low-volatility regime.", item.freshness.value)
    if regime.primary in (Regime.TREND_UP, Regime.TREND_DOWN, Regime.BREAKOUT):
        return neutral_result(NAME, CATEGORY, "Market is trending or breaking out; mean reversion is disabled.", item.freshness.value)
    supports = [level for level in levels.supports if level.price <= close]
    resistances = [level for level in levels.resistances if level.price >= close]
    support = min(supports, key=lambda level: close - level.price, default=None)
    resistance = min(resistances, key=lambda level: level.price - close, default=None)
    proximity = context.config.zone_proximity_atr * atr
    if rsi <= 35 and support is not None and close - support.price <= proximity:
        direction = Direction.BULLISH
        level = support
        zone_low = level.price - atr * 0.25
        zone_high = level.price + atr * 0.15
        stop = level.price - atr * (0.4 + context.config.atr_buffer)
        condition = "Entry after a closed-candle hold at confirmed support with RSI exiting oversold."
    elif rsi >= 65 and resistance is not None and resistance.price - close <= proximity:
        direction = Direction.BEARISH
        level = resistance
        zone_low = level.price - atr * 0.15
        zone_high = level.price + atr * 0.25
        stop = level.price + atr * (0.4 + context.config.atr_buffer)
        condition = "Entry after a closed-candle rejection at confirmed resistance with RSI exiting overbought."
    else:
        return neutral_result(NAME, CATEGORY, "RSI is not at an extreme near confirmed range boundaries.", item.freshness.value)
    confidence = 0.42
    supporting = [f"rsi={rsi:.1f}", f"confirmed_level={level.price:g}", f"regime={regime.primary.value}"]
    contradicting: tuple[str, ...] = ()
    if (direction is Direction.BULLISH and rsi <= 30) or (direction is Direction.BEARISH and rsi >= 70):
        confidence += 0.1
    if regime.primary is Regime.RANGE:
        confidence += 0.08
    if context.higher_timeframe_direction is direction:
        confidence += 0.06
    elif context.higher_timeframe_direction in (Direction.BULLISH, Direction.BEARISH):
        confidence -= 0.1
        contradicting += ("higher_timeframe_bias=OPPOSITE",)
    confidence = max(0.0, min(1.0, round(confidence, 3)))
    if confidence < context.config.min_confidence:
        return neutral_result(NAME, CATEGORY, "Mean-reversion evidence is below the configured confidence minimum.", item.freshness.value)
    return StrategyResult(
        strategy=NAME, category=CATEGORY, direction=direction, pattern=Pattern.RANGE,
        applicable=confidence >= context.config.min_confidence, confidence=confidence,
        freshness=item.freshness.value,
        entry_zones=(PriceZone(round(zone_low, 5), round(zone_high, 5), "RANGE_BOUNDARY",
                               f"Range boundary at {level.price:g}"),),
        stop_level=round(stop, 5), entry_conditions=condition,
        invalidation=f"Close through the confirmed level {level.price:g} by more than 0.25 ATR invalidates the range premise.",
        supporting=tuple(supporting), contradicting=contradicting,
        explanation=f"Mean reversion {direction.value.lower()} toward the opposite range boundary; "
                    f"RSI {rsi:.1f} near confirmed level {level.price:g}.",
    )
