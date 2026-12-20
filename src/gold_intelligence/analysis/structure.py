"""Causal swing and break-of-structure analysis over closed OHLC candles.

Default pivots use two left and two right closed candles. Confirmed swing
availability is timestamped at the final right candle's close, not the pivot
candle. Potential tail pivots are reported separately and never affect bias or
BOS/CHoCH detection.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
import math
from typing import Sequence

from gold_intelligence.market_data.models import Candle, Timeframe


class StructureBias(str, Enum):
    BULLISH = "BULLISH"
    BEARISH = "BEARISH"
    NEUTRAL = "NEUTRAL"


class SwingKind(str, Enum):
    HIGH = "SWING_HIGH"
    LOW = "SWING_LOW"


class SwingClassification(str, Enum):
    SWING_HIGH = "SWING_HIGH"
    HIGHER_HIGH = "HH"
    LOWER_HIGH = "LH"
    EQUAL_HIGH = "EQH"
    SWING_LOW = "SWING_LOW"
    HIGHER_LOW = "HL"
    LOWER_LOW = "LL"
    EQUAL_LOW = "EQL"


class ConfirmationStatus(str, Enum):
    CONFIRMED = "CONFIRMED"
    POTENTIAL = "POTENTIAL"


class BreakKind(str, Enum):
    BOS = "BOS"
    CHOCH = "CHoCH"


@dataclass(frozen=True, slots=True)
class SwingPoint:
    symbol: str
    timeframe: Timeframe
    provider: str
    candle_timestamp: datetime
    candle_index: int
    price: float
    kind: SwingKind
    classification: SwingClassification | None
    status: ConfirmationStatus
    confirmed_at: datetime | None
    left_bars: int
    right_bars: int
    note: str = ""


@dataclass(frozen=True, slots=True)
class StructureBreak:
    symbol: str
    timeframe: Timeframe
    provider: str
    candle_timestamp: datetime
    candle_index: int
    confirmed_at: datetime
    direction: StructureBias
    kind: BreakKind
    level: float
    level_timestamp: datetime
    prior_bias: StructureBias
    status: ConfirmationStatus = ConfirmationStatus.CONFIRMED


@dataclass(frozen=True, slots=True)
class StructureAnalysis:
    symbol: str
    timeframe: Timeframe | None
    provider: str
    analysis_timestamp: datetime
    closed_candle_count: int
    confirmed_swings: tuple[SwingPoint, ...]
    potential_swings: tuple[SwingPoint, ...]
    breaks: tuple[StructureBreak, ...]
    bias: StructureBias
    warnings: tuple[str, ...]


def analyze_structure(
    candles: Sequence[Candle],
    *,
    as_of: datetime,
    left_bars: int = 2,
    right_bars: int = 2,
    equality_tolerance: float = 0.0,
) -> StructureAnalysis:
    """Analyze confirmed structure as knowable at ``as_of`` (UTC-aware).

    ``candles`` may include an open/current bar; it is excluded unless its
    timeframe close boundary is at or before ``as_of``. All input candles must
    be strictly chronological and share symbol, timeframe, and provider.
    """
    if as_of.tzinfo is None:
        raise ValueError("as_of must be timezone-aware")
    if left_bars < 1 or right_bars < 1:
        raise ValueError("left_bars and right_bars must be positive")
    if not math.isfinite(equality_tolerance) or equality_tolerance < 0:
        raise ValueError("equality_tolerance must be finite and non-negative")
    cutoff = as_of.astimezone(timezone.utc)
    _validate_candles(candles)
    if candles:
        symbol, timeframe, provider = candles[0].symbol, candles[0].timeframe, candles[0].provider
    else:
        symbol, timeframe, provider = "", "", ""

    closed_indexed = [
        (original_index, candle)
        for original_index, candle in enumerate(candles)
        if _candle_close(candle) <= cutoff
    ]
    closed = [candle for _, candle in closed_indexed]
    if not closed:
        warnings = ("No closed candles are available at analysis_timestamp.",)
        return StructureAnalysis(symbol, timeframe, provider, cutoff, 0, (), (), (), StructureBias.NEUTRAL, warnings)

    # Build candidate pivots and retain their chronological indices for causal processing.
    candidates: list[tuple[int, SwingKind, float, bool, int]] = []
    ambiguous_pivots = False
    count = len(closed)
    for pivot_index in range(left_bars, count):
        right_count = min(right_bars, count - pivot_index - 1)
        pivot = closed[pivot_index]
        left = closed[pivot_index - left_bars:pivot_index]
        right = closed[pivot_index + 1:pivot_index + 1 + right_count]
        highs = [item.high for item in (*left, *right)]
        lows = [item.low for item in (*left, *right)]

        # Strict extremum avoids arbitrarily choosing one candle from tied pivots.
        high_unique = bool(highs) and all(pivot.high > value for value in highs)
        low_unique = bool(lows) and all(pivot.low < value for value in lows)
        fully_confirmable = right_count == right_bars
        if fully_confirmable:
            if high_unique:
                candidates.append((pivot_index, SwingKind.HIGH, pivot.high, True, right_count))
            elif any(pivot.high == value for value in highs):
                ambiguous_pivots = True
            if low_unique:
                candidates.append((pivot_index, SwingKind.LOW, pivot.low, True, right_count))
            elif any(pivot.low == value for value in lows):
                ambiguous_pivots = True
        else:
            if high_unique:
                candidates.append((pivot_index, SwingKind.HIGH, pivot.high, False, right_count))
            if low_unique:
                candidates.append((pivot_index, SwingKind.LOW, pivot.low, False, right_count))

    # Classify only confirmed pivots against the immediately preceding confirmed
    # pivot of the same kind. Potential points deliberately have no classification.
    prior_high: float | None = None
    prior_low: float | None = None
    confirmed_points: list[tuple[int, SwingPoint]] = []
    potential_points: list[SwingPoint] = []
    for pivot_index, kind, price, confirmed, right_count in sorted(candidates, key=lambda item: (item[0], item[1].value)):
        original_index, pivot = closed_indexed[pivot_index]
        if confirmed:
            confirmation_index = pivot_index + right_bars
            confirmation_time = _candle_close(closed[confirmation_index])
            if kind is SwingKind.HIGH:
                if prior_high is None:
                    classification = SwingClassification.SWING_HIGH
                elif price > prior_high + equality_tolerance:
                    classification = SwingClassification.HIGHER_HIGH
                elif price < prior_high - equality_tolerance:
                    classification = SwingClassification.LOWER_HIGH
                else:
                    classification = SwingClassification.EQUAL_HIGH
                prior_high = price
            else:
                if prior_low is None:
                    classification = SwingClassification.SWING_LOW
                elif price > prior_low + equality_tolerance:
                    classification = SwingClassification.HIGHER_LOW
                elif price < prior_low - equality_tolerance:
                    classification = SwingClassification.LOWER_LOW
                else:
                    classification = SwingClassification.EQUAL_LOW
                prior_low = price
            point = SwingPoint(
                symbol, timeframe, provider, pivot.timestamp, original_index, price, kind,
                classification, ConfirmationStatus.CONFIRMED, confirmation_time,
                left_bars, right_bars,
            )
            confirmed_points.append((confirmation_index, point))
        else:
            more_needed = right_bars - right_count
            potential_points.append(SwingPoint(
                symbol, timeframe, provider, pivot.timestamp, original_index, price, kind,
                None, ConfirmationStatus.POTENTIAL, None, left_bars, right_bars,
                f"Candidate exceeds all available neighbors; {more_needed} more closed right candle(s) required.",
            ))

    breaks, bias, break_warnings = _find_breaks(closed_indexed, confirmed_points)
    warnings: list[str] = list(break_warnings)
    if count < left_bars + right_bars + 1:
        warnings.append(f"Insufficient closed history for a complete {left_bars}+1+{right_bars} swing window.")
    if ambiguous_pivots:
        warnings.append("Tied extrema in a complete pivot window were excluded as ambiguous swings.")
    if potential_points:
        warnings.append("Potential tail swings are unconfirmed and excluded from structure bias and break events.")
    return StructureAnalysis(
        symbol, timeframe, provider, cutoff, count,
        tuple(point for _, point in confirmed_points), tuple(potential_points),
        tuple(breaks), bias, tuple(warnings),
    )


def _find_breaks(
    closed_indexed: list[tuple[int, Candle]],
    points: list[tuple[int, SwingPoint]],
) -> tuple[list[StructureBreak], StructureBias, list[str]]:
    """Scan candle closes in order; a level is usable only after confirmation."""
    bias = StructureBias.NEUTRAL
    events: list[StructureBreak] = []
    eligible: list[SwingPoint] = []
    consumed: set[tuple[SwingKind, datetime]] = set()
    warnings: list[str] = []
    points_by_confirmation: dict[int, list[SwingPoint]] = {}
    for confirmation_index, point in points:
        points_by_confirmation.setdefault(confirmation_index, []).append(point)

    for local_index, (original_index, candle) in enumerate(closed_indexed):
        # A level confirmed at this candle's close is not considered breakable
        # by that same close; it only becomes available on a later candle.
        highs = [p for p in eligible if p.kind is SwingKind.HIGH]
        lows = [p for p in eligible if p.kind is SwingKind.LOW]
        if local_index > 0:
            previous_close = closed_indexed[local_index - 1][1].close
            candidates: list[tuple[SwingPoint, StructureBias]] = []
            if highs:
                high_level = highs[-1]
                high_key = (high_level.kind, high_level.candle_timestamp)
                if high_key not in consumed and previous_close <= high_level.price and candle.close > high_level.price:
                    candidates.append((high_level, StructureBias.BULLISH))
            if lows:
                low_level = lows[-1]
                low_key = (low_level.kind, low_level.candle_timestamp)
                if low_key not in consumed and previous_close >= low_level.price and candle.close < low_level.price:
                    candidates.append((low_level, StructureBias.BEARISH))
            if len(candidates) > 1:
                warnings.append(
                    f"Conflicting upward/downward break conditions at {candle.timestamp.isoformat()}; "
                    "neither event nor bias change was emitted."
                )
                eligible.extend(points_by_confirmation.get(local_index, []))
                continue
            for point, direction in candidates:
                prior_bias = bias
                kind = BreakKind.CHOCH if prior_bias not in (StructureBias.NEUTRAL, direction) else BreakKind.BOS
                events.append(StructureBreak(
                    candle.symbol, candle.timeframe, candle.provider,
                    candle.timestamp, original_index, _candle_close(candle), direction,
                    kind, point.price, point.candle_timestamp, prior_bias,
                ))
                bias = direction
                consumed.add((point.kind, point.candle_timestamp))
        eligible.extend(points_by_confirmation.get(local_index, []))
    return events, bias, warnings


def _candle_close(candle: Candle) -> datetime:
    return candle.timestamp + timedelta(seconds=candle.timeframe.seconds)


def _validate_candles(candles: Sequence[Candle]) -> None:
    previous: Candle | None = None
    for candle in candles:
        if not isinstance(candle, Candle):
            raise TypeError("structure analysis requires normalized Candle values")
        if previous is not None:
            if (candle.symbol, candle.timeframe, candle.provider) != (previous.symbol, previous.timeframe, previous.provider):
                raise ValueError("structure input must have one symbol, timeframe, and provider")
            if candle.timestamp <= previous.timestamp:
                raise ValueError("candles must be strictly chronological without duplicate timestamps")
        previous = candle
