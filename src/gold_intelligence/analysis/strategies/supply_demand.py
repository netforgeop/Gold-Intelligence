"""Confirmed supply/demand zone retest strategy."""
from __future__ import annotations

from ..multi_timeframe_models import Direction
from ..zones import ZoneDirection, ZoneFreshness
from .base import (
    Pattern, PriceZone, StrategyCategory, StrategyContext, StrategyResult, neutral_result,
)

NAME = "supply_demand"
CATEGORY = StrategyCategory.ORDER_FLOW


def evaluate(context: StrategyContext) -> StrategyResult:
    item, close, atr = context.item, context.close, context.atr
    zones = item.zones
    if not context.fresh or close is None or atr is None or atr <= 0 or zones is None:
        return neutral_result(NAME, CATEGORY, "Decision timeframe is stale or lacks confirmed zones.", item.freshness.value)
    proximity = context.config.zone_proximity_atr * atr
    demand = []
    supply = []
    for zone in zones.confirmed_zones:
        if zone.freshness is ZoneFreshness.INVALIDATED:
            continue
        if zone.direction is ZoneDirection.DEMAND and close >= zone.low:
            distance = 0.0 if close <= zone.high else close - zone.high
            if distance <= proximity:
                demand.append((distance, zone))
        if zone.direction is ZoneDirection.SUPPLY and close <= zone.high:
            distance = 0.0 if close >= zone.low else zone.low - close
            if distance <= proximity:
                supply.append((distance, zone))
    if not demand and not supply:
        return neutral_result(NAME, CATEGORY, "No active confirmed supply/demand zone is near price.", item.freshness.value)
    if demand and (not supply or min(demand, key=lambda item_: item_[0])[0] <= min(supply, key=lambda item_: item_[0])[0]):
        direction = Direction.BULLISH
        distance, zone = min(demand, key=lambda item_: item_[0])
        stop = zone.low - atr * context.config.atr_buffer
        condition = "Entry on a closed-candle hold at the demand zone; a close below its far edge cancels."
        evidence = (f"confirmed_demand_zone={zone.low:g}-{zone.high:g}", f"zone_freshness={zone.freshness.value}")
    else:
        direction = Direction.BEARISH
        distance, zone = min(supply, key=lambda item_: item_[0])
        stop = zone.high + atr * context.config.atr_buffer
        condition = "Entry on a closed-candle rejection at the supply zone; a close above its far edge cancels."
        evidence = (f"confirmed_supply_zone={zone.low:g}-{zone.high:g}", f"zone_freshness={zone.freshness.value}")
    confidence = {"FRESH": 0.55, "TESTED": 0.48, "MITIGATED": 0.4}.get(zone.freshness.value, 0.4)
    if zone.directional_departure_atr is not None and zone.directional_departure_atr >= 2.0:
        confidence += 0.08
    supporting = list(evidence)
    contradicting: tuple[str, ...] = ()
    if context.higher_timeframe_direction is direction:
        confidence += 0.1
    elif context.higher_timeframe_direction in (Direction.BULLISH, Direction.BEARISH):
        confidence -= 0.12
        contradicting += ("higher_timeframe_bias=OPPOSITE",)
    if distance > 0:
        supporting.append(f"distance_to_zone={distance:.2f}")
    confidence = max(0.0, min(1.0, round(confidence, 3)))
    if confidence < context.config.min_confidence:
        return neutral_result(NAME, CATEGORY, "Supply/demand evidence is below the configured confidence minimum.", item.freshness.value)
    return StrategyResult(
        strategy=NAME, category=CATEGORY, direction=direction, pattern=Pattern.SUPPLY_DEMAND,
        applicable=confidence >= context.config.min_confidence, confidence=confidence,
        freshness=item.freshness.value,
        entry_zones=(PriceZone(round(zone.low, 5), round(zone.high, 5), "CONFIRMED_ZONE",
                               f"{zone.direction.value.title()} zone {zone.low:g}-{zone.high:g}"),),
        stop_level=round(stop, 5), entry_conditions=condition,
        invalidation=f"Close beyond the zone far boundary ({zone.low if direction is Direction.BULLISH else zone.high:g}) invalidates the zone.",
        supporting=tuple(supporting), contradicting=contradicting,
        explanation=f"Confirmed {zone.direction.value.lower()} zone {zone.low:g}-{zone.high:g} "
                    f"({zone.freshness.value.lower()}, {zone.retest_count} retest(s)); "
                    f"price is {distance:.2f} away.",
    )
