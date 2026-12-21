"""Unmitigated fair-value-gap and order-block retest strategy."""
from __future__ import annotations

from ..multi_timeframe_models import Direction
from ..structure import StructureBias
from .base import (
    Pattern, PriceZone, StrategyCategory, StrategyContext, StrategyResult, neutral_result,
)

NAME = "order_blocks_fvg"
CATEGORY = StrategyCategory.ORDER_FLOW


def evaluate(context: StrategyContext) -> StrategyResult:
    item, close, atr = context.item, context.close, context.atr
    closed = context.closed
    if not context.fresh or close is None or atr is None or atr <= 0 or len(closed) < 5:
        return neutral_result(NAME, CATEGORY, "Decision timeframe is stale or history is insufficient.", item.freshness.value)
    gap = _latest_active_fvg(closed, context, close)
    block = _latest_order_block(context, close)
    candidate = None
    for candidate in (gap, block):
        if candidate is not None:
            break
    if candidate is None:
        return neutral_result(NAME, CATEGORY,
                              "No unmitigated fair-value gap or active order block is near price.",
                              item.freshness.value)
    direction, pattern, low, high, stop, label, support = candidate
    if direction is Direction.BULLISH and close < low:
        return neutral_result(NAME, CATEGORY, "Price closed below the bullish demand gap/block; zone is invalid.",
                              item.freshness.value)
    if direction is Direction.BEARISH and close > high:
        return neutral_result(NAME, CATEGORY, "Price closed above the bearish supply gap/block; zone is invalid.",
                              item.freshness.value)
    width_atr = (high - low) / atr
    distance_atr = abs(close - (high if direction is Direction.BULLISH else low)) / atr
    if distance_atr > context.config.zone_proximity_atr:
        return neutral_result(NAME, CATEGORY, "Nearest active gap/block is too far from current price.",
                              item.freshness.value)
    confidence = 0.5
    supporting = list(support)
    contradicting: tuple[str, ...] = ()
    if pattern is Pattern.FAIR_VALUE_GAP and width_atr >= 0.4:
        confidence += 0.08
        supporting.append("gap_size_above_0.4_ATR")
    if context.higher_timeframe_direction is direction:
        confidence += 0.1
    elif context.higher_timeframe_direction in (Direction.BULLISH, Direction.BEARISH):
        confidence -= 0.12
        contradicting += ("higher_timeframe_bias=OPPOSITE",)
    if item.structure is not None:
        bias_direction = (Direction.BULLISH if item.structure.bias is StructureBias.BULLISH
                          else Direction.BEARISH if item.structure.bias is StructureBias.BEARISH
                          else Direction.NEUTRAL)
        if bias_direction is direction:
            confidence += 0.08
        elif bias_direction is not Direction.NEUTRAL:
            confidence -= 0.05
    confidence = max(0.0, min(1.0, round(confidence, 3)))
    if confidence < context.config.min_confidence:
        return neutral_result(NAME, CATEGORY, "Order-flow zone evidence is below the configured confidence minimum.", item.freshness.value)
    return StrategyResult(
        strategy=NAME, category=CATEGORY, direction=direction, pattern=pattern,
        applicable=confidence >= context.config.min_confidence, confidence=confidence,
        freshness=item.freshness.value,
        entry_zones=(PriceZone(round(low, 5), round(high, 5), pattern.value, label),),
        stop_level=round(stop, 5),
        entry_conditions="Entry on a closed-candle retest of the gap/order-block zone that holds its far edge.",
        invalidation=f"Close beyond the far edge of the zone ({low:g}-{high:g}) invalidates the setup.",
        supporting=tuple(supporting), contradicting=contradicting,
        explanation=f"{pattern.value.replace('_', ' ').title()} zone {low:g}-{high:g} "
                    f"({width_atr:.2f} ATR wide, {distance_atr:.2f} ATR away).",
    )


def _latest_active_fvg(closed, context, close):
    atr = context.atr
    start = max(2, len(closed) - context.config.fvg_lookback)
    for index in range(len(closed) - 1, start - 1, -1):
        first, _, third = closed[index - 2], closed[index - 1], closed[index]
        if third.timestamp > context.as_of:
            continue
        later = closed[index + 1:]
        if third.low > first.high:
            low, high = first.high, third.low
            if high - low < context.config.fvg_min_size_atr * atr:
                continue
            if later and min(c.low for c in later) <= low:
                continue
            if close <= low:
                continue
            stop = low - atr * context.config.atr_buffer
            return (Direction.BULLISH, Pattern.FAIR_VALUE_GAP, low, high, stop,
                    f"Bullish FVG {low:g}-{high:g}", (f"unmitigated_bullish_fvg={low:g}-{high:g}",))
        if third.high < first.low:
            low, high = third.high, first.low
            if high - low < context.config.fvg_min_size_atr * atr:
                continue
            if later and max(c.high for c in later) >= high:
                continue
            if close >= high:
                continue
            stop = high + atr * context.config.atr_buffer
            return (Direction.BEARISH, Pattern.FAIR_VALUE_GAP, low, high, stop,
                    f"Bearish FVG {low:g}-{high:g}", (f"unmitigated_bearish_fvg={low:g}-{high:g}",))
    return None


def _latest_order_block(context, close):
    item, atr, closed = context.item, context.atr, context.closed
    structure = item.structure
    if structure is None or not structure.breaks:
        return None
    age_bars = (context.as_of - structure.breaks[-1].confirmed_at).total_seconds() / context.timeframe.seconds
    if age_bars < 0 or age_bars > context.config.order_block_lookback:
        return None
    event = structure.breaks[-1]
    direction = Direction.BULLISH if event.direction is StructureBias.BULLISH else Direction.BEARISH
    index = next((i for i, c in enumerate(closed) if c.timestamp == event.candle_timestamp), None)
    if index is None or index < 2:
        return None
    displacement = closed[index]
    lookback_start = max(0, index - 6)
    opposite = [c for c in closed[lookback_start:index]
                if (c.close < c.open if direction is Direction.BULLISH else c.close > c.open)]
    if not opposite:
        return None
    block_bar = opposite[-1]
    low, high = block_bar.low, block_bar.high
    after = closed[index + 1:]
    if direction is Direction.BULLISH:
        if after and min(c.low for c in after) <= low:
            pass  # first touch is allowed; only a close beyond invalidates
        if any(c.close < low for c in after) or close < low:
            return None
        stop = low - atr * context.config.atr_buffer
        label = f"Bullish order block {low:g}-{high:g}"
        evidence = (f"bullish_order_block={low:g}-{high:g}", f"displacement_body_atr={abs(displacement.close - displacement.open) / atr:.2f}")
    else:
        if any(c.close > high for c in after) or close > high:
            return None
        stop = high + atr * context.config.atr_buffer
        label = f"Bearish order block {low:g}-{high:g}"
        evidence = (f"bearish_order_block={low:g}-{high:g}", f"displacement_body_atr={abs(displacement.close - displacement.open) / atr:.2f}")
    return (direction, Pattern.ORDER_BLOCK, low, high, stop, label, evidence)
