"""Trend-following strategy: EMA alignment, structure bias and momentum pullback."""
from __future__ import annotations

from ..multi_timeframe_models import Direction, Momentum
from ..structure import StructureBias, SwingKind
from .base import (
    Pattern, PriceZone, StrategyCategory, StrategyContext, StrategyResult, neutral_result,
)

NAME = "trend_following"
CATEGORY = StrategyCategory.TREND


def evaluate(context: StrategyContext) -> StrategyResult:
    item, close, atr = context.item, context.close, context.atr
    if not context.fresh or close is None or atr is None or atr <= 0 or item.structure is None:
        return neutral_result(NAME, CATEGORY, "Decision timeframe is stale or lacks indicators.", item.freshness.value)
    structure = item.structure
    ema = dict(item.ema_values)
    ema20, ema50 = ema.get("EMA20"), ema.get("EMA50")
    if ema20 is None or ema50 is None:
        return neutral_result(NAME, CATEGORY, "EMA warm-up is incomplete.", item.freshness.value)
    if structure.bias is StructureBias.BULLISH and item.ema_alignment is Direction.BULLISH and close > ema20 >= ema50:
        direction = Direction.BULLISH
        pattern = Pattern.TREND_CONTINUATION
        lows = [s.price for s in structure.confirmed_swings
                if s.kind is SwingKind.LOW and s.price < close]
        stop = (max(lows) if lows else min(ema50, close - atr)) - atr * context.config.atr_buffer
        zone_low = max(ema20 - atr * context.config.trend_pullback_atr, stop + atr * 0.3)
        zone_high = ema20 + atr * context.config.trend_pullback_atr
        if zone_high > close:
            zone_high = close
        zone_low = min(zone_low, zone_high)
        zones = (PriceZone(round(zone_low, 5), round(zone_high, 5), "EMA_PULLBACK",
                           f"EMA20 pullback {zone_low:g}-{zone_high:g}"),)
        invalidation = f"Close below EMA50/structure low near {stop:g} invalidates the bullish trend premise."
        supporting = ["structure_bias=BULLISH", "ema_alignment=BULLISH", "close>EMA20>=EMA50"]
        contradicting = ("momentum=NEGATIVE",) if item.momentum is Momentum.NEGATIVE else ()
        confidence = 0.55 + (0.1 if item.momentum is Momentum.POSITIVE else 0.0) + (0.1 if close > ema50 else 0.0)
        if context.higher_timeframe_direction is Direction.BEARISH:
            confidence -= 0.2
            contradicting += ("higher_timeframe_bias=BEARISH",)
    elif structure.bias is StructureBias.BEARISH and item.ema_alignment is Direction.BEARISH and close < ema20 <= ema50:
        direction = Direction.BEARISH
        pattern = Pattern.TREND_CONTINUATION
        highs = [s.price for s in structure.confirmed_swings
                 if s.kind is SwingKind.HIGH and s.price > close]
        stop = (min(highs) if highs else max(ema50, close + atr)) + atr * context.config.atr_buffer
        zone_high = min(ema20 + atr * context.config.trend_pullback_atr, stop - atr * 0.3)
        zone_low = ema20 - atr * context.config.trend_pullback_atr
        if zone_low < close:
            zone_low = close
        zone_high = max(zone_low, zone_high)
        zones = (PriceZone(round(zone_low, 5), round(zone_high, 5), "EMA_PULLBACK",
                           f"EMA20 pullback {zone_low:g}-{zone_high:g}"),)
        invalidation = f"Close above EMA50/structure high near {stop:g} invalidates the bearish trend premise."
        supporting = ["structure_bias=BEARISH", "ema_alignment=BEARISH", "close<EMA20<=EMA50"]
        contradicting = ("momentum=POSITIVE",) if item.momentum is Momentum.POSITIVE else ()
        confidence = 0.55 + (0.1 if item.momentum is Momentum.NEGATIVE else 0.0) + (0.1 if close < ema50 else 0.0)
        if context.higher_timeframe_direction is Direction.BULLISH:
            confidence -= 0.2
            contradicting += ("higher_timeframe_bias=BULLISH",)
    else:
        return neutral_result(NAME, CATEGORY, "Structure bias, EMA alignment and price are not in a trend.", item.freshness.value)
    confidence = max(0.0, min(1.0, round(confidence, 3)))
    if confidence < context.config.min_confidence:
        return neutral_result(NAME, CATEGORY, "Trend evidence is below the configured confidence minimum.", item.freshness.value)
    return StrategyResult(
        strategy=NAME, category=CATEGORY, direction=direction, pattern=pattern,
        applicable=confidence >= context.config.min_confidence, confidence=confidence,
        freshness=item.freshness.value, entry_zones=zones, stop_level=round(stop, 5),
        entry_conditions="Wait for price to pull back into the EMA20 zone and hold above/below it on a closed candle.",
        invalidation=invalidation, supporting=tuple(supporting), contradicting=tuple(contradicting),
        explanation=f"Trend continuation {direction.value.lower()}: structure bias and EMA alignment agree; "
                    f"momentum is {item.momentum.value.lower()}.",
    )
