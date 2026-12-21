"""Common interface and value types for independent strategy modules."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import math
from enum import Enum
from typing import Protocol, Sequence

from gold_intelligence.market_data.models import Candle, Timeframe

from ..multi_timeframe_models import Direction, TimeframeAnalysis
from ..regime import RegimeAssessment


class StrategyCategory(str, Enum):
    TREND = "TREND_FOLLOWING"
    BREAKOUT = "BREAKOUT"
    REVERSAL = "REVERSAL"
    ORDER_FLOW = "ORDER_FLOW"
    MEAN_REVERSION = "MEAN_REVERSION"
    WYCKOFF = "WYCKOFF"


class Pattern(str, Enum):
    TREND_CONTINUATION = "TREND_CONTINUATION"
    TREND_REVERSAL = "TREND_REVERSAL"
    BREAKOUT = "BREAKOUT"
    FALSE_BREAKOUT = "FALSE_BREAKOUT"
    LIQUIDITY_SWEEP = "LIQUIDITY_SWEEP"
    RANGE = "RANGE"
    ORDER_BLOCK = "ORDER_BLOCK"
    FAIR_VALUE_GAP = "FAIR_VALUE_GAP"
    SUPPLY_DEMAND = "SUPPLY_DEMAND"
    SPRING = "SPRING"
    UPTHRUST = "UPTHRUST"
    NONE = "NONE"


@dataclass(frozen=True, slots=True)
class PriceZone:
    low: float
    high: float
    kind: str
    label: str

    def __post_init__(self) -> None:
        if not (math.isfinite(self.low) and math.isfinite(self.high)) or self.low <= 0 or self.high < self.low:
            raise ValueError("price zone bounds must be finite, positive and ordered")


@dataclass(frozen=True, slots=True)
class StrategyConfig:
    atr_period: int = 14
    atr_buffer: float = 0.2
    trend_pullback_atr: float = 0.3
    breakout_max_break_age_bars: int = 3
    sweep_lookback: int = 10
    sweep_max_age_bars: int = 3
    fvg_lookback: int = 30
    fvg_min_size_atr: float = 0.15
    order_block_lookback: int = 12
    zone_proximity_atr: float = 1.5
    range_lookback: int = 24
    range_max_efficiency: float = 0.25
    range_min_width_atr: float = 0.8
    range_max_width_atr: float = 5.0
    range_min_volume_contraction: float = 0.6
    range_max_volume_expansion: float = 2.5
    min_confidence: float = 0.4

    def __post_init__(self) -> None:
        if self.atr_period < 1 or self.fvg_lookback < 3 or self.range_lookback < 5:
            raise ValueError("strategy config windows are too small")
        for value in (self.atr_buffer, self.trend_pullback_atr, self.fvg_min_size_atr,
                      self.zone_proximity_atr, self.range_min_width_atr):
            if not math.isfinite(value) or value < 0:
                raise ValueError("strategy config distances must be finite and non-negative")


@dataclass(frozen=True, slots=True)
class StrategyContext:
    symbol: str
    timeframe: Timeframe
    as_of: datetime
    item: TimeframeAnalysis
    closed: tuple[Candle, ...]
    regime: RegimeAssessment
    higher_timeframe_direction: Direction
    config: StrategyConfig

    @property
    def close(self) -> float | None:
        return self.item.latest_close

    @property
    def atr(self) -> float | None:
        return self.regime.atr if self.regime.atr is not None else self.item.atr

    @property
    def fresh(self) -> bool:
        return self.item.freshness.value == "FRESH"


@dataclass(frozen=True, slots=True)
class StrategyResult:
    strategy: str
    category: StrategyCategory
    direction: Direction
    pattern: Pattern
    applicable: bool
    confidence: float
    freshness: str
    entry_zones: tuple[PriceZone, ...]
    stop_level: float | None
    entry_conditions: str
    invalidation: str
    supporting: tuple[str, ...]
    contradicting: tuple[str, ...]
    explanation: str

    def __post_init__(self) -> None:
        if not math.isfinite(self.confidence) or not 0.0 <= self.confidence <= 1.0:
            raise ValueError("strategy confidence must be between zero and one")
        if self.direction is not Direction.NEUTRAL and not self.applicable:
            raise ValueError("a directional strategy result must be applicable")


class Strategy(Protocol):
    NAME: str

    def evaluate(self, context: StrategyContext) -> StrategyResult: ...


def neutral_result(name: str, category: StrategyCategory, reason: str, freshness: str = "UNKNOWN",
                   pattern: Pattern = Pattern.NONE, direction: Direction = Direction.NEUTRAL,
                   supporting: tuple[str, ...] = (), contradicting: tuple[str, ...] = ()) -> StrategyResult:
    return StrategyResult(
        strategy=name, category=category, direction=direction, pattern=pattern,
        applicable=False, confidence=0.0, freshness=freshness, entry_zones=(), stop_level=None,
        entry_conditions="No entry condition met.", invalidation="No active setup.",
        supporting=supporting, contradicting=contradicting, explanation=reason,
    )
