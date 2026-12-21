"""Deterministic market-regime classification for the decision timeframe."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Sequence

from gold_intelligence.market_data.models import Candle

from .indicators import calculate_atr
from .multi_timeframe_models import Direction, TimeframeAnalysis
from .structure import StructureBias


class Regime(str, Enum):
    TREND_UP = "TREND_UP"
    TREND_DOWN = "TREND_DOWN"
    RANGE = "RANGE"
    BREAKOUT = "BREAKOUT"
    FALSE_BREAKOUT = "FALSE_BREAKOUT"
    UNDEFINED = "UNDEFINED"


class VolatilityRegime(str, Enum):
    LOW = "LOW"
    NORMAL = "NORMAL"
    HIGH = "HIGH"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True, slots=True)
class RegimeAssessment:
    primary: Regime
    volatility: VolatilityRegime
    efficiency_ratio: float | None
    atr: float | None
    atr_ratio: float | None
    sweep_direction: Direction | None
    explanation: str


def _closed(candles: Sequence[Candle], as_of: datetime, timeframe_seconds: int) -> list[Candle]:
    cutoff = as_of.astimezone(timezone.utc)
    return [
        candle for candle in candles
        if isinstance(candle, Candle)
        and candle.timestamp + timedelta(seconds=timeframe_seconds) <= cutoff
    ]


def _efficiency_ratio(closes: Sequence[float], window: int) -> float | None:
    if len(closes) < window + 1:
        return None
    segment = list(closes[-(window + 1):])
    path = sum(abs(b - a) for a, b in zip(segment, segment[1:]))
    if path <= 0:
        return 0.0
    return abs(segment[-1] - segment[0]) / path


def _atr_ratio(closed: Sequence[Candle], period: int = 14, window: int = 50) -> tuple[float | None, float | None]:
    if len(closed) < period + 2:
        return None, None
    values = calculate_atr(closed, period).values
    current = next((value for value in reversed(values) if value is not None), None)
    history = [value for value in values[-window - 1:-1] if value is not None and value > 0]
    if current is None or not history:
        return None, None
    average = sum(history) / len(history)
    if average <= 0:
        return None, None
    return current, current / average


def _recent_sweep(closed: Sequence[Candle], lookback: int = 10) -> Direction | None:
    if len(closed) < lookback + 2:
        return None
    for candle in reversed(closed[-3:]):
        index = closed.index(candle)
        prior = closed[max(0, index - lookback - 1):index]
        if len(prior) < 3:
            continue
        prior_high = max(item.high for item in prior)
        prior_low = min(item.low for item in prior)
        if candle.high > prior_high and candle.close < prior_high and candle.close < candle.open:
            return Direction.BEARISH
        if candle.low < prior_low and candle.close > prior_low and candle.close > candle.open:
            return Direction.BULLISH
    return None


def classify_regime(item: TimeframeAnalysis, candles: Sequence[Candle], as_of: datetime) -> RegimeAssessment:
    closed = _closed(candles, as_of, item.timeframe.seconds)
    atr, ratio = _atr_ratio(closed)
    if ratio is None:
        volatility = VolatilityRegime.UNKNOWN
    elif ratio >= 1.5:
        volatility = VolatilityRegime.HIGH
    elif ratio <= 0.7:
        volatility = VolatilityRegime.LOW
    else:
        volatility = VolatilityRegime.NORMAL
    efficiency = _efficiency_ratio([c.close for c in closed], 20)
    if not closed or item.latest_close is None:
        return RegimeAssessment(Regime.UNDEFINED, VolatilityRegime.UNKNOWN, None, atr, ratio, None,
                                "No closed decision-timeframe candles are available.")
    sweep = _recent_sweep(closed)
    structure = item.structure
    bias = structure.bias if structure is not None else StructureBias.NEUTRAL
    recent_break = bool(structure and structure.breaks
                        and (as_of - structure.breaks[-1].confirmed_at).total_seconds() <= 3 * item.timeframe.seconds)
    if sweep is not None:
        primary = Regime.FALSE_BREAKOUT
        detail = "A recent candle swept a prior swing extreme and closed back inside the prior range."
    elif recent_break and (efficiency is None or efficiency >= 0.25):
        primary = Regime.BREAKOUT
        detail = "A confirmed structure break occurred within the last three candles."
    elif bias is StructureBias.BULLISH and item.ema_alignment is Direction.BULLISH:
        primary = Regime.TREND_UP
        detail = "Structure bias and EMA alignment are both bullish."
    elif bias is StructureBias.BEARISH and item.ema_alignment is Direction.BEARISH:
        primary = Regime.TREND_DOWN
        detail = "Structure bias and EMA alignment are both bearish."
    elif efficiency is not None and efficiency < 0.2 and bias is StructureBias.NEUTRAL:
        primary = Regime.RANGE
        detail = "Low directional efficiency with neutral structure indicates a range."
    elif (item.ema_alignment is Direction.BULLISH and (efficiency or 0.0) >= 0.3
          and item.trend is Direction.BULLISH):
        primary = Regime.TREND_UP
        detail = "Bullish EMA alignment with a trending path."
    elif (item.ema_alignment is Direction.BEARISH and (efficiency or 0.0) >= 0.3
          and item.trend is Direction.BEARISH):
        primary = Regime.TREND_DOWN
        detail = "Bearish EMA alignment with a trending path."
    elif efficiency is not None and efficiency < 0.2:
        primary = Regime.RANGE
        detail = "Low directional efficiency indicates a range-bound market."
    else:
        primary = Regime.UNDEFINED
        detail = "No clear trend, range or breakout regime is confirmed."
    text = f"{detail} Efficiency ratio: {efficiency:.2f}." if efficiency is not None else detail
    if ratio is not None:
        text += f" ATR is {ratio:.2f}x its recent average ({volatility.value.lower()} volatility)."
    return RegimeAssessment(primary, volatility, efficiency, atr, ratio,
                            sweep if primary is Regime.FALSE_BREAKOUT else None, text)
