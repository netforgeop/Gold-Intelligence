"""Confirmed structure-break breakout strategy (BOS continuation or CHoCH reversal)."""
from __future__ import annotations

from ..multi_timeframe_models import Direction
from ..structure import BreakKind, StructureBias
from .base import (
    Pattern, PriceZone, StrategyCategory, StrategyContext, StrategyResult, neutral_result,
)

NAME = "breakout"
CATEGORY = StrategyCategory.BREAKOUT


def evaluate(context: StrategyContext) -> StrategyResult:
    item, close, atr = context.item, context.close, context.atr
    if not context.fresh or close is None or atr is None or atr <= 0 or item.structure is None:
        return neutral_result(NAME, CATEGORY, "Decision timeframe is stale or lacks structure.", item.freshness.value)
    structure = item.structure
    breaks = structure.breaks
    if not breaks:
        return neutral_result(NAME, CATEGORY, "No confirmed BOS/CHoCH is available.", item.freshness.value)
    event = breaks[-1]
    age_bars = (context.as_of - event.confirmed_at).total_seconds() / context.timeframe.seconds
    if age_bars < 0 or age_bars > context.config.breakout_max_break_age_bars:
        return neutral_result(NAME, CATEGORY,
                              f"Latest confirmed break is {age_bars:.1f} bars old and expired.", item.freshness.value)
    if age_bars > 0 and event.confirmed_at > context.as_of:
        return neutral_result(NAME, CATEGORY, "Break timestamp is after the analysis cut.", item.freshness.value)
    direction = Direction.BULLISH if event.direction is StructureBias.BULLISH else Direction.BEARISH
    if direction is Direction.BULLISH and close <= event.level:
        return neutral_result(NAME, CATEGORY, "Price closed back below the broken level; breakout failed.", item.freshness.value)
    if direction is Direction.BEARISH and close >= event.level:
        return neutral_result(NAME, CATEGORY, "Price closed back above the broken level; breakout failed.", item.freshness.value)
    fresh_bars = max(1.0, float(len(context.closed)))
    distance_atr = abs(close - event.level) / atr
    confidence = 0.45
    if distance_atr <= 1.0:
        confidence += 0.15
    elif distance_atr > 2.0:
        confidence -= 0.15
    if event.kind is BreakKind.BOS:
        confidence += 0.1
        pattern = Pattern.BREAKOUT
    else:
        pattern = Pattern.TREND_REVERSAL
    if context.regime.volatility.value == "HIGH":
        confidence += 0.05
    if context.higher_timeframe_direction is direction:
        confidence += 0.1
        supporting_htf = True
    else:
        supporting_htf = False
        confidence -= 0.1
    confidence = max(0.0, min(1.0, round(confidence, 3)))
    if confidence < context.config.min_confidence:
        return neutral_result(NAME, CATEGORY, "Breakout evidence is below the configured confidence minimum.", item.freshness.value)
    if direction is Direction.BULLISH:
        stop = event.level - atr * context.config.atr_buffer
        zone = PriceZone(round(min(event.level, close), 5), round(max(event.level, close - atr * 0.25), 5),
                         "BREAKOUT_RETEST", f"Broken resistance retest near {event.level:g}")
    else:
        stop = event.level + atr * context.config.atr_buffer
        zone = PriceZone(round(max(event.level, close - atr * 0.25), 5), round(max(event.level, close), 5),
                         "BREAKOUT_RETEST", f"Broken support retest near {event.level:g}")
    contradicting = () if supporting_htf else ("higher_timeframe_bias=OPPOSITE",)
    supporting = (f"confirmed_{event.kind.value}={event.level:g}", "close_beyond_level")
    return StrategyResult(
        strategy=NAME, category=CATEGORY, direction=direction, pattern=pattern,
        applicable=confidence >= context.config.min_confidence, confidence=confidence,
        freshness=item.freshness.value, entry_zones=(zone,), stop_level=round(stop, 5),
        entry_conditions=f"Entry only on a candle close holding beyond {event.level:g} or on a shallow retest of it.",
        invalidation=f"Close back beyond {event.level:g} against the breakout direction invalidates the setup.",
        supporting=supporting, contradicting=contradicting,
        explanation=f"{event.kind.value} breakout {direction.value.lower()} at {event.level:g}, "
                    f"{age_bars:.1f} bars ago; price is {distance_atr:.2f} ATR away from the level.",
    )
