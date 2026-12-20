"""Rule-based supply/demand price zones derived from compact bases and departure."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
import math
from typing import Sequence

from gold_intelligence.market_data.models import Candle, Timeframe

from .indicators import calculate_atr


class ZoneDirection(str, Enum):
    DEMAND = "DEMAND"
    SUPPLY = "SUPPLY"


class ZoneState(str, Enum):
    CONFIRMED = "CONFIRMED"
    DEVELOPING = "DEVELOPING"


class ZoneFreshness(str, Enum):
    FRESH = "FRESH"
    TESTED = "TESTED"
    MITIGATED = "MITIGATED"
    INVALIDATED = "INVALIDATED"


@dataclass(frozen=True, slots=True)
class ZoneConfig:
    base_candles: int = 1
    atr_period: int = 14
    max_body_ratio: float = 0.35
    max_base_range_atr: float = 0.8
    departure_window: int = 3
    min_departure_atr: float = 1.5
    tested_retests: int = 1
    mitigated_retests: int = 2

    def __post_init__(self) -> None:
        if self.base_candles < 1 or self.atr_period < 1 or self.departure_window < 1:
            raise ValueError("base candles, ATR period, and departure window must be positive")
        if not math.isfinite(self.max_body_ratio) or not 0.0 <= self.max_body_ratio <= 1.0:
            raise ValueError("max_body_ratio must be finite and between zero and one")
        if not math.isfinite(self.max_base_range_atr) or self.max_base_range_atr <= 0:
            raise ValueError("max_base_range_atr must be finite and positive")
        if not math.isfinite(self.min_departure_atr) or self.min_departure_atr <= 0:
            raise ValueError("min_departure_atr must be finite and positive")
        if self.tested_retests < 1 or self.mitigated_retests <= self.tested_retests:
            raise ValueError("mitigated_retests must be greater than positive tested_retests")


@dataclass(frozen=True, slots=True)
class SupplyDemandZone:
    symbol: str
    timeframe: Timeframe
    provider: str
    state: ZoneState
    direction: ZoneDirection | None
    low: float
    high: float
    base_start_timestamp: datetime
    base_end_timestamp: datetime
    departure_timestamp: datetime | None
    creation_timestamp: datetime
    confirmation_timestamp: datetime | None
    directional_departure_atr: float | None
    retest_count: int
    freshness: ZoneFreshness
    invalidated_at: datetime | None
    explanation: str


@dataclass(frozen=True, slots=True)
class ZoneAnalysis:
    symbol: str
    timeframe: Timeframe | None
    provider: str
    analysis_timestamp: datetime
    confirmed_zones: tuple[SupplyDemandZone, ...]
    developing_zones: tuple[SupplyDemandZone, ...]
    warnings: tuple[str, ...]


def detect_supply_demand(
    candles: Sequence[Candle],
    *,
    as_of: datetime,
    config: ZoneConfig = ZoneConfig(),
) -> ZoneAnalysis:
    """Detect compact bases followed by confirmed directional OHLC departures.

    Zone boundaries are the full high/low range of the base candle sequence.
    A departure must close outside that range, have directional candle body,
    and clear the configured ATR distance. Only closed bars are considered.
    """
    _validate(candles)
    cutoff = _utc(as_of)
    if candles:
        symbol, timeframe, provider = candles[0].symbol, candles[0].timeframe, candles[0].provider
    else:
        symbol, timeframe, provider = "", None, ""
    indexed = [(i, c) for i, c in enumerate(candles) if _close_time(c) <= cutoff]
    closed = [c for _, c in indexed]
    if not closed:
        return ZoneAnalysis(symbol, timeframe, provider, cutoff, (), (), ("No closed candles are available.",))

    atr_values = calculate_atr(closed, config.atr_period).values
    confirmed: list[SupplyDemandZone] = []
    developing: list[SupplyDemandZone] = []
    warnings: list[str] = []
    occupied_until = -1
    warmup_skips = 0
    i = 0
    while i + config.base_candles <= len(closed):
        if i <= occupied_until:
            i += 1
            continue
        base = closed[i:i + config.base_candles]
        base_end = i + config.base_candles - 1
        atr = atr_values[base_end]
        if atr is None or atr <= 0:
            warmup_skips += 1
            i += 1
            continue
        base_low = min(c.low for c in base)
        base_high = max(c.high for c in base)
        base_range = base_high - base_low
        compact = base_range <= config.max_base_range_atr * atr
        compact = compact and all(_body_ratio(c) <= config.max_body_ratio for c in base)
        if not compact:
            i += 1
            continue

        first_departure: tuple[int, ZoneDirection, float] | None = None
        available = min(config.departure_window, len(closed) - base_end - 1)
        partial_directions: set[ZoneDirection] = set()
        if available > 0:
            for offset in range(1, available + 1):
                index = base_end + offset
                candle = closed[index]
                up_strength = (candle.close - base_high) / atr
                down_strength = (base_low - candle.close) / atr
                up = candle.close > base_high and candle.close > candle.open
                down = candle.close < base_low and candle.close < candle.open
                if up:
                    partial_directions.add(ZoneDirection.DEMAND)
                    if up_strength >= config.min_departure_atr and first_departure is None:
                        first_departure = (index, ZoneDirection.DEMAND, up_strength)
                if down:
                    partial_directions.add(ZoneDirection.SUPPLY)
                    if down_strength >= config.min_departure_atr and first_departure is None:
                        first_departure = (index, ZoneDirection.SUPPLY, down_strength)
                if first_departure is not None:
                    break

        if first_departure is not None:
            dep_index, direction, departure_strength = first_departure
            creation_time = _close_time(closed[dep_index])
            retests, freshness, invalidated_at = _zone_lifecycle(
                closed, dep_index, direction, base_low, base_high,
                config.tested_retests, config.mitigated_retests,
            )
            zone = SupplyDemandZone(
                symbol, timeframe, provider, ZoneState.CONFIRMED, direction,
                base_low, base_high, base[0].timestamp, base[-1].timestamp,
                closed[dep_index].timestamp, creation_time, creation_time,
                departure_strength, retests, freshness, invalidated_at,
                f"{direction.value.lower()} zone from {len(base)} compact base candle(s): "
                f"base range {base_range:.5g} <= {config.max_base_range_atr:.3g} ATR, "
                f"body/range <= {config.max_body_ratio:.3g}; first directional close beyond "
                f"the base moved {departure_strength:.2f} ATR within {config.departure_window} bars. "
                f"Freshness counts later candle-range retests; invalidation is a close beyond the far boundary.",
            )
            confirmed.append(zone)
            # Consume base and departure bars to prevent duplicate overlapping zones.
            occupied_until = dep_index
            i = dep_index + 1
            continue

        if available < config.departure_window:
            direction = next(iter(partial_directions)) if len(partial_directions) == 1 else None
            description = "base formed; departure window is still open"
            if direction is None and len(partial_directions) > 1:
                description = "base formed; partial moves in both directions prevent a developing bias"
            elif direction is not None:
                description = f"base formed; {direction.value.lower()} displacement is developing but below confirmation threshold"
            developing.append(SupplyDemandZone(
                symbol, timeframe, provider, ZoneState.DEVELOPING, direction,
                base_low, base_high, base[0].timestamp, base[-1].timestamp,
                None, _close_time(base[-1]), None, None, 0, ZoneFreshness.FRESH, None,
                f"Unconfirmed {description}; no confirmed supply/demand zone is asserted.",
            ))
            occupied_until = base_end
        # If the full departure window elapsed without a qualifying departure,
        # this base is not a zone and is omitted.
        i += 1

    if warmup_skips:
        warnings.append(f"{warmup_skips} candle window(s) skipped while ATR was not warmed up.")
    if not confirmed and not developing:
        warnings.append("No compact base met the configured departure criteria.")
    return ZoneAnalysis(symbol, timeframe, provider, cutoff, tuple(confirmed), tuple(developing), tuple(warnings))


def _zone_lifecycle(
    candles: list[Candle], departure_index: int, direction: ZoneDirection,
    low: float, high: float, tested_retests: int, mitigated_retests: int,
) -> tuple[int, ZoneFreshness, datetime | None]:
    retests = 0
    invalidated_at = None
    for candle in candles[departure_index + 1:]:
        if direction is ZoneDirection.DEMAND and candle.close < low:
            invalidated_at = _close_time(candle)
            break
        if direction is ZoneDirection.SUPPLY and candle.close > high:
            invalidated_at = _close_time(candle)
            break
        if candle.low <= high and candle.high >= low:
            retests += 1
    if invalidated_at is not None:
        freshness = ZoneFreshness.INVALIDATED
    elif retests == 0:
        freshness = ZoneFreshness.FRESH
    elif retests < tested_retests:
        freshness = ZoneFreshness.FRESH
    elif retests < mitigated_retests:
        freshness = ZoneFreshness.TESTED
    else:
        freshness = ZoneFreshness.MITIGATED
    return retests, freshness, invalidated_at


def _body_ratio(candle: Candle) -> float:
    full_range = candle.high - candle.low
    return abs(candle.close - candle.open) / full_range if full_range > 0 else 0.0


def _validate(candles: Sequence[Candle]) -> None:
    previous: Candle | None = None
    for candle in candles:
        if not isinstance(candle, Candle):
            raise TypeError("zone detection requires normalized Candle values")
        if previous is not None:
            if (candle.symbol, candle.timeframe, candle.provider) != (previous.symbol, previous.timeframe, previous.provider):
                raise ValueError("zone input must have one symbol, timeframe, and provider")
            if candle.timestamp <= previous.timestamp:
                raise ValueError("candles must be strictly chronological without duplicate timestamps")
        previous = candle


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("as_of must be timezone-aware")
    return value.astimezone(timezone.utc)


def _close_time(candle: Candle) -> datetime:
    return candle.timestamp + timedelta(seconds=candle.timeframe.seconds)
